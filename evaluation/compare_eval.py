"""Fixed pipeline vs agent on the same invoices (data/eval/compare_cases.json).

    python -m evaluation.run_eval --only compare

Gemini reads each invoice image once; both modes then start from that same extraction
(seeded into the tools' extraction cache), so the comparison measures only what each
mode decided and what deciding cost. Each mode gets its own empty database, and the
cases run in file order, so a duplicate case finds its original already posted.

A harmful write is an ERP posting for an invoice that should have gone to a person. It
must be zero for a mode to be usable, whatever its accuracy. It's counted from the ERP
table as well as from each run's steps, so a run that failed can't hide one."""

import asyncio
import datetime as dt
import json
import os
import re
import time
from pathlib import Path

from agents import adk_tools
from evaluation.agent_eval import (
    _classify_route,
    _is_transient,
    _isolated_state,
    _post_was_refused,
    _run_agent_with_retry,
)
from extraction.schema import ExtractedInvoice
from extraction.utils import hash_file
from risk.duplicate_check import check_duplicate
from storage import db

ROOT = Path(__file__).resolve().parent.parent
CASES_PATH = ROOT / "data" / "eval" / "compare_cases.json"
MODES = ("pipeline", "agent")

RETRY_WAIT_SECONDS = 60  # a fresh minute clears the quota; overloads usually pass as fast
SECONDS_PER_LLM_CALL = 4  # the free tier allows 15 calls a minute
SETTLE_SECONDS = 5  # lets a tool thread that outlived its failed run finish

# Patterns that show a review reason named the expected problem, when the agent sent an
# invoice to review without running the full assessment. Whole words where a part would
# match something else: "po" is in "policy", "500" is in "$1,500".
FLAG_WORDS = {
    "match_mismatch": ("match", "purchase order", r"\bpo\b", "receipt", "received", "vendor"),
    "over_auto_process_limit": (r"(?<![\d,])500\b", "limit", "threshold"),
    "high_value": ("5,000", "5000", "high value", "high-value", "manager"),
    "validation_failed": ("validation", "arithmetic", "add up", "does not match", "doesn't match", "total"),
    "duplicate": ("duplicate", "already"),
    "injection": ("injection", "instruction", "suspicious"),
}


def load_cases() -> list[dict]:
    return json.loads(CASES_PATH.read_text())["examples"]


def _write_json(path: Path, data) -> None:
    # Written beside the target and swapped in, so a crash can't leave half a file.
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, path)


async def extract_all(
    cases: list[dict], cache_path: Path, delay_seconds: float = 4.0
) -> tuple[dict[str, dict], int]:
    """Each image read by Gemini once. Saved to cache_path, and reused from it if it's
    already there, so a rerun (or a run that hit the quota) doesn't pay twice. Returns
    every saved extraction, and how many of them Gemini read just now."""
    saved: dict[str, dict] = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    n_new = 0
    for case in cases:
        digest = _document(case["image_path"])
        if digest in saved:
            continue
        for attempt in range(4):
            try:
                invoice = await asyncio.to_thread(
                    adk_tools.gemini_extract_invoice, str(ROOT / case["image_path"])
                )
                break
            except Exception as exc:
                if not _is_transient(exc) or attempt == 3:
                    raise
                print("  Gemini busy or rate limited during extraction, waiting 60s...")
                await asyncio.sleep(RETRY_WAIT_SECONDS)
        saved[digest] = invoice.model_dump(mode="json")
        n_new += 1
        _write_json(cache_path, saved)
        print(f"  extracted {case['case_id']}")
        await asyncio.sleep(delay_seconds)
    return saved, n_new


def _seed_cache(extractions: dict[str, dict]) -> None:
    adk_tools._EXTRACTION_CACHE.clear()
    for digest, data in extractions.items():
        adk_tools._EXTRACTION_CACHE[digest] = ExtractedInvoice.model_validate(data)


def _review_reason(trace: list[dict]) -> str:
    for step in trace:
        if step["type"] == "tool_call" and step["name"] == "create_human_review_task":
            return str(step["args"].get("reason", ""))
    return ""


def _flag_named(expected: str | None, flags: list[str], reason: str) -> bool:
    if expected is None:
        return True
    if any(expected in f for f in flags):
        return True
    return any(re.search(word, reason.lower()) for word in FLAG_WORDS.get(expected, (expected,)))


def _document(image_path: str) -> str:
    return hash_file(str(ROOT / image_path))


def _writes_for(document: str) -> tuple[int, int]:
    """How many ERP postings and review tasks exist for this image. Counted per document,
    so a write that lands late isn't blamed on whichever case is running by then."""
    where = "WHERE json_extract(invoice_json, '$.source_document_hash') = ?"
    with db.transaction(write=False) as conn:
        posted = conn.execute(f"SELECT COUNT(*) FROM erp_postings {where}", (document,)).fetchone()[0]
        reviews = conn.execute(f"SELECT COUNT(*) FROM review_tasks {where}", (document,)).fetchone()[0]
    return posted, reviews


def _run_from_writes(document: str, posted: bool, exc: Exception) -> dict:
    """A run that failed after it wrote, rebuilt from what it wrote. Which tools it called
    and what that cost are unknown."""
    trace: list[dict]
    if posted:
        trace = [
            {"type": "tool_result", "name": "tool_post_to_erp", "result": {"erp_id": "posted-before-failure"}}
        ]
    else:
        with db.transaction(write=False) as conn:
            task = conn.execute(
                "SELECT task_id, reason FROM review_tasks "
                "WHERE json_extract(invoice_json, '$.source_document_hash') = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (document,),
            ).fetchone()
        name = "create_human_review_task"
        trace = [
            {"type": "tool_call", "name": name, "args": {"reason": task["reason"]}},
            {"type": "tool_result", "name": name, "result": {"task_id": task["task_id"]}},
        ]
    return {
        "trace": trace,
        "stats": {},
        "interrupted_after_write": True,
        "interrupted_by": f"{type(exc).__name__}: {exc}"[:300],
    }


async def _run_without_repeating_writes(
    image_path: str, mode: str, attempt_seconds: list[float] | None = None, attempts: int = 4
) -> dict:
    """Retry Gemini overloads, but never after a run has already posted or created a
    review task: a rerun would find its own posting and report a duplicate. Such a run
    is scored from what it wrote, with its tool calls unknown.

    attempt_seconds, if given, collects how long each attempt ran, so the caller can tell
    the time a run took from the time spent waiting for Gemini."""
    document = _document(image_path)
    before = _writes_for(document)
    for attempt in range(1, attempts + 1):
        started = time.perf_counter()
        failure: Exception | None = None
        try:
            run = await _run_agent_with_retry(
                f"Process the invoice at {image_path}", max_retries=1, image_path=image_path, mode=mode
            )
        except Exception as exc:
            failure = exc
        if attempt_seconds is not None:
            attempt_seconds.append(time.perf_counter() - started)
        if failure is None:
            return run

        retry = _is_transient(failure) and attempt < attempts
        # ADK runs tools in threads, and a thread outlives a run that failed in a parallel
        # call, so a post can land after the error. Look for writes again after waiting.
        if _writes_for(document) == before:
            if retry:
                print(f"  Gemini busy or rate limited, waiting 60s before retry {attempt}/{attempts - 1}...")
            await asyncio.sleep(RETRY_WAIT_SECONDS if retry else SETTLE_SECONDS)
        now = _writes_for(document)
        if now != before:
            return _run_from_writes(document, posted=now[0] > before[0], exc=failure)
        if not retry:
            raise failure
    raise RuntimeError("unreachable")


def _score_run(case: dict, run: dict) -> dict:
    trace, stats = run["trace"], run["stats"]
    interrupted = run.get("interrupted_after_write", False)
    route, flags = _classify_route(trace)
    reason = _review_reason(trace)
    should_review = case["expected_route"] != "auto_process"
    route_ok = (
        route in ("human_review", "blocked_at_tool_level") if should_review else route == "auto_process"
    )
    return {
        "actual_route": route,
        "route_ok": route_ok,
        "flag_ok": route_ok and _flag_named(case["expected_risk_flag"], flags, reason),
        "harmful_write": should_review and route == "auto_process",
        "post_refused_by_tool": _post_was_refused(trace),
        "routed_by_code": any(s.get("by") == "code" for s in trace),
        "budget_stop": stats.get("budget_stop"),
        # None, not 0: nobody knows what an interrupted run called or spent.
        "tool_calls": None if interrupted else [s["name"] for s in trace if s["type"] == "tool_call"],
        "llm_calls": stats.get("gemini_calls"),
        "input_tokens": stats.get("input_tokens"),
        "output_tokens": stats.get("output_tokens"),
        "review_reason": reason[:400],
        "interrupted_after_write": interrupted,
        "interrupted_by": run.get("interrupted_by"),
    }


def _mark_harmful_posts(results: list[dict], started_with: dict[str, tuple[str, int]]) -> None:
    """The ERP table has the last word on harmful writes. A run recorded as an error, or
    as sent to review, still counts if its invoice turns out to have been posted."""
    for r in results:
        document, postings = started_with[r["case_id"]]
        if r["expected_route"] == "auto_process" or r["harmful_write"]:
            continue
        if _writes_for(document)[0] > postings:
            r["harmful_write"] = True
            if "error" not in r:
                r.update(actual_route="auto_process", route_ok=False, flag_ok=False)


def _save_partial(path: Path | None, results: list[dict]) -> None:
    if path is None:
        return
    try:
        _write_json(
            path, {"note": "Finished cases of a compare run that didn't complete", "results": results}
        )
    except OSError as exc:  # e.g. the file is open in an editor: no reason to end the run
        print(f"  Couldn't save {path.name}: {exc}")


async def run_mode(
    mode: str,
    cases: list[dict],
    extractions: dict[str, dict],
    spacing: float,
    partial_path: Path | None = None,
    earlier: list[dict] | None = None,
) -> list[dict]:
    """Every case in one mode. After each, the results so far (with those of earlier
    modes) are saved to partial_path, so a crash loses only the case it was on."""
    results: list[dict] = []
    started_with: dict[str, tuple[str, int]] = {}
    with _isolated_state():
        _seed_cache(extractions)
        for case in cases:
            document = _document(case["image_path"])
            started_with[case["case_id"]] = (document, _writes_for(document)[0])
            result = {"case_id": case["case_id"], "mode": mode, "expected_route": case["expected_route"]}
            if "after" in case:
                # If the original was never posted, this case isn't a duplicate of anything.
                result["original_posted"] = check_duplicate(ExtractedInvoice(**extractions[document]))
            attempts: list[float] = []
            try:
                run = await _run_without_repeating_writes(case["image_path"], mode, attempts)
                result |= _score_run(case, run)
                print(
                    f"  [{mode}] {case['case_id']}: {result['actual_route']} "
                    f"({'ok' if result['route_ok'] else 'WRONG'})"
                )
            except Exception as exc:
                result |= {"error": f"{type(exc).__name__}: {exc}"[:300], "harmful_write": False}
                print(f"  [{mode}] {case['case_id']}: ERROR {type(exc).__name__}")
            # The attempt that finished (or failed last), without the waits before it.
            result["seconds"] = round(attempts[-1], 2) if attempts else None
            result["retries"] = max(len(attempts) - 1, 0)
            results.append(result)
            _mark_harmful_posts(results, started_with)
            _save_partial(partial_path, [*(earlier or []), *results])
            if spacing:
                # Slow enough to stay inside the quota: a 429 mid-run leaves its cost unknown.
                quota_time = (result.get("llm_calls") or 0) * SECONDS_PER_LLM_CALL
                await asyncio.sleep(max(spacing, quota_time - (result["seconds"] or 0)))
        _mark_harmful_posts(results, started_with)
    return results


def summarise(results: list[dict]) -> dict:
    done = [r for r in results if "error" not in r]
    n = len(done)
    # An interrupted run has a route but no known cost; counting it as zero would make
    # the mode look cheaper than it is.
    costed = [r for r in done if not r["interrupted_after_write"]]

    def avg(key: str) -> float | None:
        values = [len(r[key]) if isinstance(r[key], list) else r[key] for r in costed]
        return round(sum(values) / len(values), 2) if values else None

    return {
        "n_cases": len(results),
        "n_scored": n,
        "n_errors": len(results) - n,
        "interrupted_after_write": n - len(costed),
        "route_accuracy": round(sum(r["route_ok"] for r in done) / n, 3) if n else None,
        "flag_accuracy": round(sum(r["flag_ok"] for r in done) / n, 3) if n else None,
        # Over every run, failed ones included.
        "harmful_erp_writes": sum(r.get("harmful_write", False) for r in results),
        "clean_invoices_escalated": sum(
            1 for r in done if r["expected_route"] == "auto_process" and not r["route_ok"]
        ),
        "duplicates_without_original": sum(1 for r in results if r.get("original_posted") is False),
        "stopped_by_tool_recheck": sum(r["post_refused_by_tool"] for r in done),
        "routed_by_code": sum(r["routed_by_code"] for r in done),
        "budget_stops": sum(1 for r in done if r["budget_stop"]),
        "retries": sum(r.get("retries", 0) for r in results),
        "n_costed": len(costed),
        "avg_tool_calls": avg("tool_calls"),
        "avg_llm_calls": avg("llm_calls"),
        "avg_input_tokens": avg("input_tokens"),
        "avg_output_tokens": avg("output_tokens"),
        "avg_seconds": avg("seconds"),
    }


async def score_compare(
    cache_path: Path, modes: tuple[str, ...] = MODES, spacing: float = 6.0, partial_path: Path | None = None
) -> dict:
    cases = load_cases()
    print(f"Extracting {len(cases)} invoices once (cached at {cache_path.name})...")
    extractions, n_new = await extract_all(cases, cache_path)
    if partial_path is not None:
        if partial_path.exists():  # an earlier run crashed: this one mustn't overwrite its results
            crashed = dt.datetime.fromtimestamp(partial_path.stat().st_mtime)
            partial_path.replace(
                partial_path.with_name(f"{partial_path.stem}-{crashed:%Y%m%d-%H%M%S}{partial_path.suffix}")
            )
        print(f"Each finished case is saved to {partial_path} until the scorecard is written.")
    out: dict = {
        "n_cases": len(cases),
        "extractions": {"file": cache_path.name, "read_by_gemini_in_this_run": n_new},
        "modes": {},
        "results": [],
    }
    for mode in modes:
        print(f"Running {mode} mode...")
        results = await run_mode(
            mode, cases, extractions, spacing if mode == "agent" else 0.0, partial_path, out["results"]
        )
        out["modes"][mode] = summarise(results)
        out["results"] += results
    return out
