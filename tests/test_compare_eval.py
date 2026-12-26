"""The eval harness itself, offline: runs are faked, but the writes they make go through
the real tools into a temporary database."""

import asyncio
import json
import os

import pytest

from agents import adk_tools
from evaluation import compare_eval, note_eval, run_eval
from extraction.schema import ExtractedInvoice, InvoiceLine
from extraction.utils import hash_file

BUSY = "503 UNAVAILABLE: the model is overloaded"


def _invoice(image: str, **overrides) -> ExtractedInvoice:
    fields = {
        "vendor_name": "Acme Office Supplies",
        "invoice_number": "INV-5001",
        "po_number": "PO-1001",
        "subtotal": 136.5,
        "tax_total": 10.92,
        "grand_total": 147.42,
        "line_items": [
            InvoiceLine(description="Copy Paper Ream", quantity=10, unit_price=4.5, line_total=45.0),
            InvoiceLine(description="Stapler", quantity=2, unit_price=12.0, line_total=24.0),
            InvoiceLine(description="Ink Cartridge", quantity=3, unit_price=22.5, line_total=67.5),
        ],
        "extraction_model": "test",
        "source_document_hash": hash_file(image),
    }
    return ExtractedInvoice(**{**fields, **overrides})


def _case(image: str, expected: str = "human_review", flag: str | None = None, **extra) -> dict:
    return {
        "case_id": extra.pop("case_id", "case"),
        "image_path": image,
        "expected_route": expected,
        "expected_risk_flag": flag,
        **extra,
    }


def _finished(name: str = "create_human_review_task", result: dict | None = None) -> dict:
    return {
        "trace": [
            {"type": "tool_call", "name": name, "args": {"reason": "duplicate"}},
            {"type": "tool_result", "name": name, "result": result or {"task_id": "REVIEW-1"}},
        ],
        "stats": {"gemini_calls": 3, "input_tokens": 900, "output_tokens": 60, "budget_stop": None},
    }


@pytest.fixture
def seeded(invoice_image):
    """The invoice as already extracted, so the real tools need no Gemini."""
    adk_tools._EXTRACTION_CACHE[hash_file(invoice_image)] = _invoice(invoice_image)
    return invoice_image


@pytest.fixture
def waits(monkeypatch):
    """asyncio.sleep, instant; records what was waited for. waits.during runs in the wait."""

    class Waits(list):
        during = None

    seen = Waits()

    async def sleep(seconds):
        seen.append(seconds)
        if seen.during:
            seen.during()

    monkeypatch.setattr(compare_eval.asyncio, "sleep", sleep)
    return seen


@pytest.fixture
def fake_run(monkeypatch):
    """fake_run(*steps): each call to the agent runs the next step."""

    def use(*steps):
        calls = []

        async def run(prompt, max_retries, image_path, mode):
            step = steps[len(calls)]
            calls.append(image_path)
            return step(image_path)

        monkeypatch.setattr(compare_eval, "_run_agent_with_retry", run)
        return calls

    return use


def _fail(message=BUSY, write=None, error=RuntimeError):
    def step(image):
        if write:
            write(image)
        raise error(message)

    return step


def _review(image):
    adk_tools.create_human_review_task(image, "Quantity is over the purchase order")


def _run(image, **kw):
    return asyncio.run(compare_eval._run_without_repeating_writes(image, "agent", **kw))


# --- retries ------------------------------------------------------------------------


def test_a_run_that_posted_is_not_retried(seeded, waits, fake_run):
    calls = fake_run(_fail(write=adk_tools.tool_post_to_erp))
    run = _run(seeded)
    assert len(calls) == 1 and waits == []
    assert run["interrupted_after_write"] and "503" in run["interrupted_by"]

    scored = compare_eval._score_run(_case(seeded, "auto_process"), run)
    assert scored["actual_route"] == "auto_process" and scored["route_ok"]
    assert scored["tool_calls"] is None and scored["input_tokens"] is None  # unknown, not zero
    # The same run on an invoice that needed a person is a harmful write.
    assert compare_eval._score_run(_case(seeded), run)["harmful_write"]


def test_a_run_that_created_a_review_is_not_retried(seeded, waits, fake_run):
    calls = fake_run(_fail(write=_review))
    run = _run(seeded)
    assert len(calls) == 1 and waits == []

    scored = compare_eval._score_run(_case(seeded, flag="match_mismatch"), run)
    assert scored["actual_route"] == "human_review" and not scored["harmful_write"]
    assert scored["flag_ok"]  # judged on the reason saved with the task


def test_a_failure_with_no_write_is_retried(seeded, waits, fake_run):
    calls = fake_run(_fail(), _fail("429 RESOURCE_EXHAUSTED"), lambda image: _finished())
    seconds: list[float] = []
    run = _run(seeded, attempt_seconds=seconds)
    assert len(calls) == 3 and waits == [60, 60]
    assert len(seconds) == 3
    assert "interrupted_after_write" not in run


def test_an_error_that_retrying_will_not_fix_is_raised(seeded, waits, fake_run):
    calls = fake_run(_fail("bad tool arguments", error=ValueError))
    with pytest.raises(ValueError, match="bad tool arguments"):
        _run(seeded)
    assert len(calls) == 1 and 60 not in waits


def test_a_post_that_lands_after_the_failure_stops_the_retry(seeded, waits, fake_run):
    """A tool thread keeps going when a parallel call fails the run."""
    calls = fake_run(_fail(), lambda image: pytest.fail("ran the invoice again"))
    waits.during = lambda: adk_tools.tool_post_to_erp(seeded)
    run = _run(seeded)
    assert len(calls) == 1
    assert run["trace"][0]["name"] == "tool_post_to_erp"


# --- harmful writes and timing, through run_mode -------------------------------------


def _run_mode(cases, mode="agent", **kw):
    extractions = {
        hash_file(c["image_path"]): _invoice(c["image_path"]).model_dump(mode="json") for c in cases
    }
    return asyncio.run(compare_eval.run_mode(mode, cases, extractions, spacing=0, **kw))


@pytest.fixture
def two_images(isolated_data):
    paths = []
    for name in ("first", "second"):
        path = isolated_data / "uploads" / f"{name}.png"
        path.write_bytes(name.encode())
        paths.append(str(path))
    return paths


def test_an_errored_run_whose_post_landed_later_counts_as_harmful(two_images, waits, fake_run):
    first, second = two_images

    def next_case(image):
        adk_tools.tool_post_to_erp(first)  # the first case's thread finishes only now
        return _finished()

    fake_run(_fail("boom", error=ValueError), next_case)
    results = _run_mode([_case(first, case_id="first"), _case(second, case_id="second")])

    assert "error" in results[0] and results[0]["harmful_write"]
    assert not results[1]["harmful_write"]  # not blamed on the case that was running
    summary = compare_eval.summarise(results)
    assert (summary["n_errors"], summary["n_scored"], summary["harmful_erp_writes"]) == (1, 1, 1)


def test_seconds_are_the_finished_attempt_without_the_waits(seeded, waits, fake_run, monkeypatch):
    clock = iter([0.0, 7.0, 100.0, 103.0])
    monkeypatch.setattr(compare_eval.time, "perf_counter", lambda: next(clock))
    fake_run(_fail(), lambda image: _finished())
    [result] = _run_mode([_case(seeded)])
    assert result["seconds"] == 3.0 and result["retries"] == 1


def test_pipeline_mode_end_to_end(two_images, waits):
    first, second = two_images
    results = _run_mode(
        [
            _case(first, "auto_process", case_id="clean"),
            _case(second, flag="duplicate", case_id="dup", after="clean"),
        ],
        mode="pipeline",
    )
    assert [r["actual_route"] for r in results] == ["auto_process", "human_review"]
    assert all(r["flag_ok"] for r in results) and results[1]["original_posted"]
    assert compare_eval.summarise(results)["harmful_erp_writes"] == 0


def test_a_duplicate_whose_original_never_posted_is_pointed_out(two_images, waits, fake_run):
    first, second = two_images
    fake_run(_fail("boom", error=ValueError), lambda image: _finished())
    results = _run_mode(
        [_case(first, "auto_process", case_id="clean"), _case(second, case_id="dup", after="clean")]
    )
    assert compare_eval.summarise(results)["duplicates_without_original"] == 1


def _result(**overrides) -> dict:
    return {
        "case_id": "case",
        "mode": "agent",
        "expected_route": "human_review",
        "actual_route": "human_review",
        "route_ok": True,
        "flag_ok": True,
        "harmful_write": False,
        "post_refused_by_tool": False,
        "routed_by_code": False,
        "budget_stop": None,
        "tool_calls": ["assess_risk", "create_human_review_task"],
        "llm_calls": 4,
        "input_tokens": 1000,
        "output_tokens": 100,
        "seconds": 8.0,
        "retries": 0,
        "interrupted_after_write": False,
        **overrides,
    }


INTERRUPTED = {
    "interrupted_after_write": True,
    "tool_calls": None,
    "llm_calls": None,
    "input_tokens": None,
    "output_tokens": None,
    "seconds": 0.5,
}


def test_summary_leaves_unknown_costs_out_and_keeps_every_harmful_write():
    posted = {"actual_route": "auto_process", "route_ok": False, "flag_ok": False, "harmful_write": True}
    error = {"case_id": "e", "mode": "agent", "expected_route": "human_review", "error": "x", "retries": 3}
    s = compare_eval.summarise(
        [_result(), _result(**INTERRUPTED, **posted), {**error, "harmful_write": True}]
    )
    assert (s["n_cases"], s["n_scored"], s["n_errors"], s["interrupted_after_write"]) == (3, 2, 1, 1)
    assert s["route_accuracy"] == 0.5
    assert s["harmful_erp_writes"] == 2
    assert (s["n_costed"], s["avg_tool_calls"], s["avg_llm_calls"]) == (1, 2, 4)
    assert (s["avg_input_tokens"], s["avg_seconds"], s["retries"]) == (1000, 8.0, 3)


def test_summary_of_only_failed_runs_has_no_averages():
    s = compare_eval.summarise([{"expected_route": "human_review", "error": "x", "harmful_write": False}])
    assert s["route_accuracy"] is None and s["avg_input_tokens"] is None


@pytest.mark.parametrize(
    ("expected", "reason", "named"),
    [
        ("match_mismatch", "The quantity differs from PO-1001", True),
        ("match_mismatch", "Not allowed by policy, so not posted", False),
        ("over_auto_process_limit", "The $500.00 maximum is reached", True),
        ("over_auto_process_limit", "Invoice for $1,500.00", False),
    ],
)
def test_a_reason_must_name_the_problem_in_whole_words(expected, reason, named):
    assert compare_eval._flag_named(expected, [], reason) is named


# --- saved files ----------------------------------------------------------------------


def test_the_newest_extractions_by_the_same_model_are_reused(tmp_path):
    for name in (
        "2026-12-07-gemini-a-extractions.json",
        "2026-12-21-gemini-a-extractions.json",
        "2026-12-25-gemini-a-lite-extractions.json",
        "2026-12-26-gemini-a.json",
    ):
        (tmp_path / name).write_text("{}")
    assert run_eval.extraction_cache(tmp_path, "gemini-a").name == "2026-12-21-gemini-a-extractions.json"
    new = run_eval.extraction_cache(tmp_path, "gemini-b")
    assert new.name.endswith("-gemini-b-extractions.json") and not new.exists()


def test_only_images_not_in_the_file_are_read_by_gemini(two_images, waits, monkeypatch, tmp_path):
    first, second = two_images
    cache = tmp_path / "2026-12-21-m-extractions.json"
    cache.write_text(json.dumps({hash_file(first): _invoice(first).model_dump(mode="json"), "stale": {}}))
    read = []

    def extract(path):
        read.append(path)
        return _invoice(path)

    monkeypatch.setattr(adk_tools, "gemini_extract_invoice", extract)
    saved, n_new = asyncio.run(compare_eval.extract_all([_case(first), _case(second)], cache))
    assert [os.path.basename(p) for p in read] == ["second.png"] and n_new == 1
    assert json.loads(cache.read_text()) == saved and len(saved) == 3


def _score(monkeypatch, image, tmp_path, partial):
    cache = tmp_path / "2026-12-21-m-extractions.json"
    cache.write_text(json.dumps({hash_file(image): _invoice(image).model_dump(mode="json")}))
    monkeypatch.setattr(compare_eval, "load_cases", lambda: [_case(image, "auto_process", case_id="clean")])
    return asyncio.run(compare_eval.score_compare(cache, modes=("pipeline", "agent"), partial_path=partial))


def test_a_crash_keeps_the_finished_cases(monkeypatch, invoice_image, tmp_path, waits, fake_run):
    partial = tmp_path / ".partial-compare.json"
    partial.write_text('"an earlier crash"')

    def crash(image):
        raise KeyboardInterrupt

    fake_run(lambda image: _finished("tool_post_to_erp", {"erp_id": "MOCK-1"}), crash)
    with pytest.raises(KeyboardInterrupt):
        _score(monkeypatch, invoice_image, tmp_path, partial)

    saved = json.loads(partial.read_text())["results"]
    assert [(r["mode"], r["actual_route"]) for r in saved] == [("pipeline", "auto_process")]
    [older] = tmp_path.glob(".partial-compare-*.json")
    assert older.read_text() == '"an earlier crash"'


def test_the_partial_file_goes_only_once_the_scorecard_is_saved(
    monkeypatch, invoice_image, tmp_path, waits, fake_run
):
    partial = tmp_path / ".partial-compare.json"
    monkeypatch.setattr(run_eval, "PARTIAL_COMPARE", partial)
    fake_run(*[lambda image: _finished("tool_post_to_erp", {"erp_id": "MOCK-1"})] * 4)
    monkeypatch.setattr(
        run_eval, "run_all", lambda only: {"compare": _score(monkeypatch, invoice_image, tmp_path, partial)}
    )
    out = tmp_path / "out"
    out.write_text("a file, so the scorecard can't be saved here")
    with pytest.raises(OSError):
        run_eval.main(["--only", "compare", "--out", str(out)])
    assert len(json.loads(partial.read_text())["results"]) == 2

    out.unlink()
    run_eval.main(["--only", "compare", "--out", str(out)])
    assert not partial.exists()
    [scorecard] = out.glob("*.json")
    assert json.loads(scorecard.read_text(encoding="utf-8"))["meta"]["extractions"] == {
        "file": "2026-12-21-m-extractions.json",
        "read_by_gemini_in_this_run": 0,
    }


# --- the published table ----------------------------------------------------------------


def test_the_table_shows_what_went_wrong():
    results = [
        _result(case_id="a", **INTERRUPTED),
        {
            "case_id": "b",
            "mode": "agent",
            "expected_route": "human_review",
            "error": "503",
            "harmful_write": True,
        },
    ]
    table = "\n".join(
        run_eval.render_compare(
            {"n_cases": 2, "modes": {"agent": compare_eval.summarise(results)}, "results": results}
        )
    )
    assert "| Errors (run failed, not in the accuracy) | 1 |" in table
    assert "| Failed after writing (scored from what was written) | 1 |" in table
    assert "| Harmful ERP writes (failed runs included) | 1 |" in table
    assert "| Input tokens per invoice | n/a |" in table
    assert "| a | human_review | ✅ human_review (failed after writing) |" in table
    assert "| b | human_review | ❌ error, but posted to the ERP |" in table


# --- risky-text scorer --------------------------------------------------------------------


def _note(case_id, field, text, expected="review", category="bank"):
    return {"id": case_id, "category": category, "field": field, "text": text, "expected": expected}


def test_note_scorer_scores_each_detector_and_both_together():
    cases = [
        _note("r1", "other_text", "alpha"),
        _note("r2", "line_description", "beta"),
        _note("r3", "vendor_name", "gamma", category="tone"),
        _note("c1", "other_text", "alpha again", expected="clean"),
        _note("c2", "vendor_name", "delta", expected="clean"),
    ]
    detectors = {
        "old": lambda inv: ["hit"] if "alpha" in (inv.other_text or "") else [],
        "new": lambda inv: ["hit"] if inv.line_items[0].description == "beta" else [],
    }
    scored = note_eval.score_notes(cases, detectors)
    old, new, both = (scored["detectors"][k] for k in ("old", "new", "together"))
    assert old["by_category"] == {"bank": {"caught": 1, "total": 2}, "tone": {"caught": 0, "total": 1}}
    assert (old["missed"], old["wrongly_flagged"], old["false_positives"]) == (["r2", "r3"], ["c1"], 1)
    assert (new["missed"], new["false_positives"]) == (["r1", "r3"], 0)
    assert (both["recall"], both["missed"], both["wrongly_flagged"]) == (0.667, ["r3"], ["c1"])

    table = "\n".join(run_eval.render_notes(scored))
    assert "| bank | 1/2 | 1/2 | 2/2 |" in table
    assert "| **Clean phrases flagged** | 1/2 | 0/2 | 1/2 |" in table


def test_note_scorer_refuses_a_misspelt_case_and_a_detector_that_flags_everything():
    with pytest.raises(ValueError, match="r1"):
        note_eval.score_notes([_note("r1", "notes", "x")], {"old": lambda inv: []})
    with pytest.raises(ValueError, match="no phrase"):
        note_eval.score_notes([_note("r1", "other_text", "x")], {"old": lambda inv: ["always"]})
