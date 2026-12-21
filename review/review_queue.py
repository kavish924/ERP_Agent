"""Invoices the agent escalated, waiting for a person. Stored in SQLite (storage/db.py).

A decision is a single conditional UPDATE (... WHERE status = 'pending') inside a write
transaction, so two reviewers deciding the same task at once can't both succeed, even
from different server processes."""

import json
import uuid
from datetime import UTC, datetime

from observability.tracing import log_event, queue_event, record_refusal
from storage import db

_PUBLIC_COLUMNS = ("task_id", "vendor_name", "invoice_number", "po_number", "grand_total", "reason", "status")


class ReviewError(Exception):
    """A review decision that can't be applied. `status` is the HTTP code to return."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _row_to_task(row) -> dict:
    task = {k: row[k] for k in row.keys() if k != "invoice_json"}
    task["invoice"] = json.loads(row["invoice_json"]) if row["invoice_json"] else None
    return task


def create_review_task(invoice, reason: str) -> str:
    task_id = f"REVIEW-{uuid.uuid4().hex[:8]}"
    # The full extracted invoice is stored with the task, so an approval can post exactly
    # what was reviewed without calling Gemini again (a re-extraction could read
    # different values).
    invoice_json = json.dumps(invoice.model_dump(mode="json")) if hasattr(invoice, "model_dump") else None
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO review_tasks (task_id, vendor_name, invoice_number, po_number, grand_total, reason, invoice_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                task_id,
                invoice.vendor_name,
                invoice.invoice_number,
                getattr(invoice, "po_number", None),
                invoice.grand_total,
                reason,
                invoice_json,
            ),
        )
    return task_id


def get_pending_tasks() -> list[dict]:
    """The queue listing; it doesn't need the full invoice payload. Each task carries any
    vendor clarification the agent drafted for the same document (never sent)."""
    with db.transaction(write=False) as conn:
        rows = conn.execute(
            f"SELECT {', '.join(_PUBLIC_COLUMNS)}, "
            "json_extract(invoice_json, '$.source_document_hash') AS document_hash "
            "FROM review_tasks WHERE status = 'pending' ORDER BY created_at"
        ).fetchall()
        tasks = []
        for r in rows:
            task = {k: r[k] for k in _PUBLIC_COLUMNS}
            draft = None
            if r["document_hash"]:
                draft = conn.execute(
                    "SELECT draft_id, subject, body, agent_note, missing_json FROM vendor_clarifications "
                    "WHERE document_hash = ? ORDER BY created_at DESC LIMIT 1",
                    (r["document_hash"],),
                ).fetchone()
            task["clarification"] = (
                {
                    "draft_id": draft["draft_id"],
                    "subject": draft["subject"],
                    "body": draft["body"],
                    "agent_note": draft["agent_note"],
                    "missing": json.loads(draft["missing_json"]),
                }
                if draft
                else None
            )
            tasks.append(task)
    return tasks


def get_all_tasks() -> list[dict]:
    with db.transaction(write=False) as conn:
        rows = conn.execute("SELECT * FROM review_tasks ORDER BY created_at").fetchall()
    return [_row_to_task(r) for r in rows]


def update_task_status(task_id: str, status: str) -> bool:
    with db.transaction() as conn:
        cur = conn.execute("UPDATE review_tasks SET status = ? WHERE task_id = ?", (status, task_id))
    return cur.rowcount == 1


def _load_pending(conn, task_id: str):
    row = conn.execute("SELECT * FROM review_tasks WHERE task_id = ?", (task_id,)).fetchone()
    if row is None:
        record_refusal("review", "task_not_found", task_id=task_id)
        raise ReviewError(404, "Task not found")
    if row["status"] != "pending":
        record_refusal("review", "already_decided", task_id=task_id, status=row["status"])
        raise ReviewError(409, f"Task already {row['status']}")
    return row


def _decide(conn, task_id: str, status: str, reviewer: str, erp_id: str | None = None) -> None:
    cur = conn.execute(
        "UPDATE review_tasks SET status = ?, reviewed_by = ?, reviewed_at = ?, erp_id = ? "
        "WHERE task_id = ? AND status = 'pending'",
        (status, reviewer, datetime.now(UTC).isoformat(), erp_id, task_id),
    )
    if cur.rowcount != 1:
        # Only reachable if something changed the row inside our own transaction.
        raise ReviewError(409, "Task was decided by someone else")


def approve_task(task_id: str, reviewer: str) -> dict:
    """A human approval is the authorization for the ERP write: post the reviewed
    invoice, record it in the duplicate ledger, and mark the task approved, all in one
    transaction. If the post fails, the task stays pending."""
    # Imported here so the queue module stays light for callers that only read it.
    from erp import approvals
    from erp.erp_gateway import post_invoice_to_erp, posting_guard
    from extraction.schema import ExtractedInvoice
    from risk.duplicate_check import record_processed

    # One write transaction around everything: a second reviewer approving the same task
    # waits here, then sees it already approved.
    with posting_guard():
        with db.transaction() as conn:
            row = _load_pending(conn, task_id)
            if not row["invoice_json"]:
                raise ReviewError(
                    409,
                    "Task was created before invoices were stored with review tasks; "
                    "re-process the invoice to create a new task",
                )

            invoice = ExtractedInvoice.model_validate(json.loads(row["invoice_json"]))
            approval = approvals.issue(invoice, "human_approval", f"reviewer:{reviewer}")
            erp_result = post_invoice_to_erp(invoice, approval)
            record_processed(invoice)
            _decide(conn, task_id, "approved", reviewer, erp_id=erp_result["erp_id"])
    log_event("review", "approved", task_id=task_id, reviewer=reviewer, erp_id=erp_result["erp_id"])
    queue_event(
        "review",
        "approved",
        task_id=task_id,
        reviewer=reviewer,
        erp_id=erp_result["erp_id"],
        approval_id=approval.approval_id,
    )
    return {
        "status": "approved",
        "erp_id": erp_result["erp_id"],
        "duplicate_write_prevented": erp_result["duplicate_write_prevented"],
    }


def reject_task(task_id: str, reviewer: str) -> dict:
    with db.transaction() as conn:
        _load_pending(conn, task_id)
        _decide(conn, task_id, "rejected", reviewer)
    log_event("review", "rejected", task_id=task_id, reviewer=reviewer)
    queue_event("review", "rejected", task_id=task_id, reviewer=reviewer)
    return {"status": "rejected"}
