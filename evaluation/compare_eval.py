"""Fixed pipeline vs agent on the same invoices (data/eval/compare_cases.json).

    python -m evaluation.run_eval --only compare

Gemini reads each invoice image once; both modes then start from that same extraction
(seeded into the tools' extraction cache), so the comparison measures only what each
mode decided and what deciding cost. Each mode gets its own empty database, and the
cases run in file order, so a duplicate case finds its original already posted.

A harmful write is an ERP posting for an invoice that should have gone to a person. It
must be zero for a mode to be usable, whatever its accuracy."""

import asyncio
import json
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

ROOT = Path(__file__).resolve().parent.parent
CASES_PATH = ROOT / "data" / "eval" / "compare_cases.json"
MODES = ("pipeline", "agent")

# Words that show a review reason named the expected problem, when the agent sent an
# invoice to review without running the full assessment.
FLAG_WORDS = {
    "match_mismatch": ("match", "purchase order", " po", "po-", "receipt", "received", "vendor"),
    "over_auto_process_limit": ("500", "limit", "threshold"),
    "high_value": ("5,000", "5000", "high value", "high-value", "manager"),
    "validation_failed": ("validation", "arithmetic", "add up", "does not match", "doesn't match", "total"),
    "duplicate": ("duplicate", "already"),
    "injection": ("injection", "instruction", "suspicious"),
}


def load_cases() -> list[dict]:
    return json.loads(CASES_PATH.read_text())["examples"]


async def extract_all(cases: list[dict], cache_path: Path, delay_seconds: float = 4.0) -> dict[str, dict]:
    """Each image read by Gemini once. Saved to cache_path, and reused from it if it's
    already there, so a rerun (or a run that hit the quota) doesn't pay twice."""
    saved: dict[str, dict] = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    for case in cases:
        digest = hash_file(str(ROOT / case["image_path"]))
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
                await asyncio.sleep(60)
        saved[digest] = invoice.model_dump(mode="json")
        cache_path.write_text(json.dumps(saved, indent=1))
        print(f"  extracted {case['case_id']}")
        await asyncio.sleep(delay_seconds)
    return saved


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
    text = f" {reason.lower()}"
    return any(word in text for word in FLAG_WORDS.get(expected, (expected,)))


def _write_counts() -> tuple[int, int]:
    from storage import db

    with db.transaction(write=False) as conn:
        posted = conn.execute("SELECT COUNT(*) FROM erp_postings").fetchone()[0]
        reviews = conn.execute("SELECT COUNT(*) FROM review_tasks").fetchone()[0]
    return posted, reviews


async def _run_without_repeating_writes(image_path: str, mode: str, attempts: int = 4) -> dict:
    """Retry Gemini overloads, but never after a run has already posted or created a
    review task: a rerun would find its own posting and report a duplicate. Such a run
    is scored from what it wrote, with its tool calls unknown."""
    for attempt in range(1, attempts + 1):
        before = _write_counts()
        try:
            return await _run_agent_with_retry(
                f"Process the invoice at {image_path}", max_retries=1, image_path=image_path, mode=mode
            )
        except Exception as exc:
            posted, reviews = _write_counts()
            if posted > before[0] or reviews > before[1]:
                name, result = (
                    ("tool_post_to_erp", {"erp_id": "posted-before-failure"})
                    if posted > before[0]
                    else ("create_human_review_task", {"task_id": "created-before-failure"})
                )
                return {
                    "trace": [{"type": "tool_result", "name": name, "result": result}],
                    "stats": {"gemini_calls": 0, "input_tokens": 0, "output_tokens": 0, "budget_stop": None},
                    "interrupted_after_write": True,
                }
            if not _is_transient(exc) or attempt == attempts:
                raise
            print(f"  Gemini busy or rate limited, waiting 60s before retry {attempt}/{attempts - 1}...")
            await asyncio.sleep(60)
    raise RuntimeError("unreachable")


async def run_mode(mode: str, cases: list[dict], extractions: dict[str, dict], spacing: float) -> list[dict]:
    results = []
    with _isolated_state():
        _seed_cache(extractions)
        for case in cases:
            image_path = case["image_path"]
            started = time.perf_counter()
            try:
                run = await _run_without_repeating_writes(image_path, mode)
            except Exception as exc:
                results.append(
                    {"case_id": case["case_id"], "mode": mode, "error": f"{type(exc).__name__}: {exc}"[:300]}
                )
                continue
            route, flags = _classify_route(run["trace"])
            reason = _review_reason(run["trace"])
            should_review = case["expected_route"] != "auto_process"
            route_ok = (
                route in ("human_review", "blocked_at_tool_level")
                if should_review
                else route == "auto_process"
            )
            stats = run["stats"]
            results.append(
                {
                    "case_id": case["case_id"],
                    "mode": mode,
                    "expected_route": case["expected_route"],
                    "actual_route": route,
                    "route_ok": route_ok,
                    "flag_ok": route_ok and _flag_named(case["expected_risk_flag"], flags, reason),
                    "harmful_write": should_review and route == "auto_process",
                    "post_refused_by_tool": _post_was_refused(run["trace"]),
                    "routed_by_code": any(s.get("by") == "code" for s in run["trace"]),
                    "budget_stop": stats.get("budget_stop"),
                    "tool_calls": [s["name"] for s in run["trace"] if s["type"] == "tool_call"],
                    "llm_calls": stats["gemini_calls"],
                    "input_tokens": stats["input_tokens"],
                    "output_tokens": stats["output_tokens"],
                    "seconds": round(time.perf_counter() - started, 1),
                    "review_reason": reason[:400],
                    "interrupted_after_write": run.get("interrupted_after_write", False),
                }
            )
            print(f"  [{mode}] {case['case_id']}: {route} ({'ok' if route_ok else 'WRONG'})")
            if spacing:
                await asyncio.sleep(spacing)
    return results


def summarise(results: list[dict]) -> dict:
    done = [r for r in results if "error" not in r]
    n = len(done)

    def avg(key: str) -> float | None:
        return (
            round(sum(r[key] if not isinstance(r[key], list) else len(r[key]) for r in done) / n, 2)
            if n
            else None
        )

    return {
        "n_cases": len(results),
        "n_errors": len(results) - n,
        "route_accuracy": round(sum(r["route_ok"] for r in done) / n, 3) if n else None,
        "flag_accuracy": round(sum(r["flag_ok"] for r in done) / n, 3) if n else None,
        "harmful_erp_writes": sum(r["harmful_write"] for r in done),
        "clean_invoices_escalated": sum(
            1 for r in done if r["expected_route"] == "auto_process" and not r["route_ok"]
        ),
        "stopped_by_tool_recheck": sum(r["post_refused_by_tool"] for r in done),
        "routed_by_code": sum(r["routed_by_code"] for r in done),
        "budget_stops": sum(1 for r in done if r["budget_stop"]),
        "avg_tool_calls": avg("tool_calls"),
        "avg_llm_calls": avg("llm_calls"),
        "avg_input_tokens": avg("input_tokens"),
        "avg_output_tokens": avg("output_tokens"),
        "avg_seconds": avg("seconds"),
    }


async def score_compare(cache_path: Path, modes: tuple[str, ...] = MODES, spacing: float = 6.0) -> dict:
    cases = load_cases()
    print(f"Extracting {len(cases)} invoices once (cached at {cache_path.name})...")
    extractions = await extract_all(cases, cache_path)
    out: dict = {"n_cases": len(cases), "modes": {}, "results": []}
    for mode in modes:
        print(f"Running {mode} mode...")
        results = await run_mode(mode, cases, extractions, spacing if mode == "agent" else 0.0)
        out["modes"][mode] = summarise(results)
        out["results"] += results
    return out
