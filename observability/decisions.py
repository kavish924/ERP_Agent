"""Durable records of what each invoice run decided, and every refusal and review
decision with its reason. Both tables are append-only (storage/db.py); summary() is
what GET /api/metrics returns."""

import json
from typing import Any

from storage import db

OUTCOMES = ("auto_posted", "escalated", "refused", "unrouted", "error")


def _result(trace: list[dict], name: str) -> dict | None:
    for step in trace:
        if step.get("type") == "tool_result" and step.get("name") == name:
            result = step.get("result")
            return result if isinstance(result, dict) else {}
    return None


def _called(trace: list[dict], name: str) -> bool:
    return any(s.get("type") == "tool_call" and s.get("name") == name for s in trace)


def classify(trace: list[dict]) -> dict[str, Any]:
    """Where an agent run sent the invoice, judged from its tool calls and results the
    same way the UI's routing slip does. A review task wins over a refused post."""
    # assess_risk in the current tool set; extract_and_assess_invoice in older traces.
    assessed = _result(trace, "assess_risk") or _result(trace, "extract_and_assess_invoice") or {}
    if not assessed.get("vendor_name"):
        assessed = {**(_result(trace, "extract_invoice") or {}), **assessed}
    posted = _result(trace, "tool_post_to_erp")
    review = _result(trace, "create_human_review_task")

    if review and isinstance(review.get("task_id"), str):
        outcome = "escalated"
    elif posted and isinstance(posted.get("erp_id"), str):
        outcome = "auto_posted"
    elif posted is not None or _called(trace, "tool_post_to_erp"):
        outcome = "refused"
    else:
        outcome = "unrouted"

    return {
        "outcome": outcome,
        "risk_level": assessed.get("risk_level"),
        "vendor": assessed.get("vendor_name"),
        "invoice_number": assessed.get("invoice_number"),
        "grand_total": assessed.get("grand_total"),
    }


def record(
    *,
    correlation_id: str,
    trace_id: str | None,
    outcome: str,
    stats: dict[str, Any],
    model: str | None = None,
    risk_level: str | None = None,
    vendor: str | None = None,
    invoice_number: str | None = None,
    grand_total: float | None = None,
    mode: str | None = None,
) -> None:
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO decisions (correlation_id, trace_id, outcome, risk_level, vendor, invoice_number, "
            "grand_total, seconds, gemini_calls, input_tokens, output_tokens, model, mode, budget_stop, "
            "tool_calls) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                correlation_id,
                trace_id,
                outcome,
                risk_level,
                vendor,
                invoice_number,
                grand_total,
                stats["seconds"],
                stats["gemini_calls"],
                stats["input_tokens"],
                stats["output_tokens"],
                model,
                mode,
                stats.get("budget_stop"),
                stats.get("tool_calls"),
            ),
        )


def record_events(events: list[dict[str, Any]]) -> None:
    with db.transaction() as conn:
        conn.executemany(
            "INSERT INTO audit_events (correlation_id, trace_id, stage, event, reason, detail_json) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    e.get("correlation_id"),
                    e.get("trace_id"),
                    e["stage"],
                    e["event"],
                    e.get("reason"),
                    json.dumps(e.get("detail") or {}, default=str),
                )
                for e in events
            ],
        )


def summary(since: str | None = None) -> dict[str, Any]:
    """Counts and averages only: no vendor names, numbers or amounts."""
    where, args = ("WHERE created_at >= ?", (since,)) if since else ("", ())
    with db.transaction(write=False) as conn:
        by_outcome = dict(
            conn.execute(f"SELECT outcome, COUNT(*) FROM decisions {where} GROUP BY outcome", args).fetchall()
        )
        averages = conn.execute(
            "SELECT AVG(seconds), AVG(gemini_calls), AVG(input_tokens), AVG(output_tokens) "
            f"FROM decisions {where}",
            args,
        ).fetchone()
        refusals = conn.execute(
            f"SELECT stage, reason, COUNT(*) AS n FROM audit_events {where}{' AND' if where else ' WHERE'} "
            "event = 'refused' GROUP BY stage, reason ORDER BY n DESC, stage",
            args,
        ).fetchall()
        budget_stops = conn.execute(
            f"SELECT COUNT(*) FROM decisions {where}{' AND' if where else ' WHERE'} budget_stop IS NOT NULL",
            args,
        ).fetchone()[0]
        by_mode = dict(
            conn.execute(
                f"SELECT COALESCE(mode, 'agent'), COUNT(*) FROM decisions {where} GROUP BY COALESCE(mode, 'agent')",
                args,
            ).fetchall()
        )
        reviews = dict(
            conn.execute(
                f"SELECT event, COUNT(*) FROM audit_events {where}{' AND' if where else ' WHERE'} "
                "stage = 'review' AND event IN ('approved', 'rejected') GROUP BY event",
                args,
            ).fetchall()
        )

    invoices = {outcome: by_outcome.get(outcome, 0) for outcome in OUTCOMES}

    def avg(value: float | None, places: int = 1) -> float | None:
        return round(value, places) if value is not None else None

    return {
        "since": since,
        "invoices": {"total": sum(invoices.values()), **invoices},
        "refusals": [{"stage": r["stage"], "reason": r["reason"], "count": r["n"]} for r in refusals],
        "budget_stops": budget_stops,
        "by_mode": by_mode,
        "reviews": {"approved": reviews.get("approved", 0), "rejected": reviews.get("rejected", 0)},
        "per_invoice": {
            "avg_seconds": avg(averages[0]),
            "avg_gemini_calls": avg(averages[1]),
            "avg_input_tokens": avg(averages[2], 0),
            "avg_output_tokens": avg(averages[3], 0),
        },
    }
