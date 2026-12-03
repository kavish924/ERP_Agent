import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

REVIEW_TASKS_PATH = Path(__file__).parent.parent / "data" / "review_tasks.json"


class ReviewError(Exception):
    """A review decision that can't be applied. `status` is the HTTP code to return."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _load_tasks() -> list[dict]:
    if not REVIEW_TASKS_PATH.exists():
        return []
    return json.loads(REVIEW_TASKS_PATH.read_text())


def _save_tasks(tasks: list[dict]) -> None:
    REVIEW_TASKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    REVIEW_TASKS_PATH.write_text(json.dumps(tasks, indent=2))


def create_review_task(invoice, reason: str) -> str:
    task_id = f"REVIEW-{uuid.uuid4().hex[:8]}"
    tasks = _load_tasks()
    tasks.append({
        "task_id": task_id,
        "vendor_name": invoice.vendor_name,
        "invoice_number": invoice.invoice_number,
        "po_number": getattr(invoice, "po_number", None),
        "grand_total": invoice.grand_total,
        "reason": reason,
        "status": "pending",
        # The full extracted invoice, so an approval can post exactly what was reviewed
        # without calling Gemini again (a re-extraction could read different values).
        "invoice": invoice.model_dump(mode="json") if hasattr(invoice, "model_dump") else None,
    })
    _save_tasks(tasks)
    return task_id


def get_pending_tasks() -> list[dict]:
    return [_public(t) for t in _load_tasks() if t["status"] == "pending"]


def get_all_tasks() -> list[dict]:
    return _load_tasks()


def _public(task: dict) -> dict:
    """The queue listing doesn't need the full invoice payload."""
    return {k: v for k, v in task.items() if k != "invoice"}


def update_task_status(task_id: str, status: str) -> bool:
    tasks = _load_tasks()
    for t in tasks:
        if t["task_id"] == task_id:
            t["status"] = status
            _save_tasks(tasks)
            return True
    return False


def _find_pending(tasks: list[dict], task_id: str) -> dict:
    task = next((t for t in tasks if t["task_id"] == task_id), None)
    if task is None:
        raise ReviewError(404, "Task not found")
    if task["status"] != "pending":
        raise ReviewError(409, f"Task already {task['status']}")
    return task


def _stamp(task: dict, status: str, reviewer: str) -> None:
    task["status"] = status
    task["reviewed_by"] = reviewer
    task["reviewed_at"] = datetime.now(timezone.utc).isoformat()


def approve_task(task_id: str, reviewer: str) -> dict:
    """A human approval is the authorization for the ERP write: post the reviewed
    invoice, record it in the duplicate ledger, and mark the task approved."""
    # Imported here so the queue module stays light for callers that only read it.
    from erp.erp_gateway import POSTING_LOCK, post_invoice_to_erp
    from extraction.schema import ExtractedInvoice
    from risk.duplicate_check import record_processed

    # Same lock as the agent's auto-post, and it also stops two reviewers approving the
    # same task at once (both would see it as pending).
    with POSTING_LOCK:
        tasks = _load_tasks()
        task = _find_pending(tasks, task_id)
        if not task.get("invoice"):
            raise ReviewError(409, "Task was created before invoices were stored with review tasks; "
                                   "re-process the invoice to create a new task")

        invoice = ExtractedInvoice.model_validate(task["invoice"])
        erp_result = post_invoice_to_erp(invoice, authorized=True)
        record_processed(invoice)

        _stamp(task, "approved", reviewer)
        task["erp_id"] = erp_result["erp_id"]
        _save_tasks(tasks)
    return {"status": "approved", "erp_id": erp_result["erp_id"],
            "duplicate_write_prevented": erp_result["duplicate_write_prevented"]}


def reject_task(task_id: str, reviewer: str) -> dict:
    from erp.erp_gateway import POSTING_LOCK

    with POSTING_LOCK:
        tasks = _load_tasks()
        task = _find_pending(tasks, task_id)
        _stamp(task, "rejected", reviewer)
        _save_tasks(tasks)
    return {"status": "rejected"}
