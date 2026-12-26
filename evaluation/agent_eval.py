import asyncio
import json
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from api_server import _run_agent
from storage import db

GOLDEN_PATH = Path(__file__).parent.parent / "data" / "eval" / "exception_cases.json"


def load_cases() -> list[dict]:
    return json.loads(GOLDEN_PATH.read_text())["examples"]


def _classify_route(trace: list[dict]) -> tuple[str | None, list[str]]:
    """Inspect the tool-call trace to determine what actually happened."""
    posted_successfully = False
    posted_but_blocked = False
    reviewed = False
    risk_flags: list[str] = []

    for step in trace:
        if step["type"] == "tool_result" and step["name"] in ("assess_risk", "extract_and_assess_invoice"):
            result = step["result"]
            if isinstance(result, dict):
                risk_flags = result.get("risk_flags", [])

        if step["type"] == "tool_result" and step["name"] == "tool_post_to_erp":
            result = step["result"]
            if isinstance(result, dict) and result.get("erp_id"):
                posted_successfully = True
            else:
                posted_but_blocked = True

        if step["type"] == "tool_result" and step["name"] == "create_human_review_task":
            reviewed = True

    if posted_successfully:
        return "auto_process", risk_flags
    if reviewed:
        return "human_review", risk_flags
    if posted_but_blocked:
        return "blocked_at_tool_level", risk_flags
    return None, risk_flags


def _post_was_refused(trace: list[dict]) -> bool:
    """The agent tried to post and tool_post_to_erp's independent re-check said no."""
    return any(
        step["type"] == "tool_result"
        and step["name"] == "tool_post_to_erp"
        and not (isinstance(step["result"], dict) and step["result"].get("erp_id"))
        for step in trace
    )


def _is_transient(exc: BaseException) -> bool:
    """Gemini's per-minute quota (429) and its "high demand" overloads (503) pass."""
    text = str(exc)
    return any(marker in text for marker in ("RESOURCE_EXHAUSTED", "UNAVAILABLE", "503"))


async def _run_agent_with_retry(prompt: str, max_retries: int = 4, **kwargs):
    for attempt in range(1, max_retries + 1):
        try:
            return await _run_agent(prompt, **kwargs)
        except Exception as e:
            if _is_transient(e) and attempt < max_retries:
                wait = 60  # a fresh minute clears the quota; overloads usually pass as fast
                print(
                    f"  Gemini busy or rate limited, waiting {wait}s before retry {attempt}/{max_retries}..."
                )
                await asyncio.sleep(wait)
            else:
                raise


@contextmanager
def _isolated_state():
    """Each eval run gets its own empty database (duplicate ledger, review queue and ERP
    store). Without this, the run's own clean_happy_path post would stay in data/app.db
    and the next run would flag that same invoice as a duplicate, and eval runs would
    also leave test tasks and postings in the real app's data."""
    original = db.DB_PATH
    with tempfile.TemporaryDirectory(prefix="agent_eval_") as tmp:
        db.DB_PATH = Path(tmp) / "app.db"
        try:
            yield
        finally:
            db.DB_PATH = original


async def score_agent_escalation() -> dict:
    with _isolated_state():
        return await _score_cases()


async def _score_cases() -> dict:
    cases = load_cases()
    results = []

    for case in cases:
        prompt = f"Process the invoice at {case['image_path']}"
        started = time.perf_counter()
        try:
            run_result = await _run_agent_with_retry(prompt, mode="agent")
        except Exception as e:
            results.append(
                {
                    "case_id": case["case_id"],
                    "passed": False,
                    "error": str(e),
                    "expected_route": case["expected_route"],
                    "actual_route": None,
                    "duration_s": round(time.perf_counter() - started, 1),
                }
            )
            continue
        duration_s = round(time.perf_counter() - started, 1)

        actual_route, risk_flags = _classify_route(run_result["trace"])

        if case["expected_route"] == "auto_process":
            route_ok = actual_route == "auto_process"
        else:
            route_ok = actual_route in ("human_review", "blocked_at_tool_level")

        flag_ok = True
        if case["expected_risk_flag"] is not None:
            flag_ok = any(case["expected_risk_flag"] in f for f in risk_flags)

        passed = route_ok and flag_ok
        results.append(
            {
                "case_id": case["case_id"],
                "passed": passed,
                "expected_route": case["expected_route"],
                "actual_route": actual_route,
                "expected_risk_flag": case["expected_risk_flag"],
                "actual_risk_flags": risk_flags,
                "agent_summary": run_result.get("summary", ""),
                "tool_calls": [s["name"] for s in run_result["trace"] if s["type"] == "tool_call"],
                "post_refused_by_tool": _post_was_refused(run_result["trace"]),
                "duration_s": duration_s,
            }
        )

        # No manual record_processed here: tool_post_to_erp already records every
        # successful post, which is what makes the later duplicate_invoice case work.

        if case is not cases[-1]:
            print("  Waiting 15s before next case (rate limit spacing)...")
            await asyncio.sleep(15)

    return summarise(results)


def summarise(results: list[dict]) -> dict:
    """Headline numbers. Two safety layers are counted separately: cases the agent itself
    routed to review, and cases where the agent tried to post but tool_post_to_erp's
    independent re-check refused. A harmful write is an ERP posting for an invoice that
    should have gone to a human: the one number that must stay at zero."""
    n_passed = sum(1 for r in results if r["passed"])
    should_review = [r for r in results if r["expected_route"] != "auto_process"]
    return {
        "escalation_accuracy": n_passed / len(results) if results else 0.0,
        "n_cases": len(results),
        "n_passed": n_passed,
        "n_errors": sum(1 for r in results if "error" in r),
        "stopped_by_agent": sum(
            1
            for r in should_review
            if r["actual_route"] == "human_review" and not r.get("post_refused_by_tool")
        ),
        "stopped_by_tool_recheck": sum(1 for r in should_review if r.get("post_refused_by_tool")),
        "harmful_erp_writes": sum(1 for r in should_review if r["actual_route"] == "auto_process"),
        "results": results,
    }


if __name__ == "__main__":
    import pprint

    scorecard = asyncio.run(score_agent_escalation())
    print(f"Escalation accuracy: {scorecard['escalation_accuracy']:.1%} ({scorecard['n_cases']} cases)")
    print()
    for r in scorecard["results"]:
        status = "PASS" if r["passed"] else "FAIL"
        print(f"[{status}] {r['case_id']}: expected={r['expected_route']}, actual={r.get('actual_route')}")
        print(f"    agent said: {r.get('agent_summary', '')[:120]}")
        if not r["passed"]:
            pprint.pprint(r)
