import json
import uuid
from pathlib import Path

REVIEW_TASKS_PATH = Path(__file__).parent.parent / "data" / "review_tasks.json"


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
        "grand_total": invoice.grand_total,
        "reason": reason,
        "status": "pending",
    })
    _save_tasks(tasks)
    return task_id

def get_pending_tasks() -> list[dict]:
    return [t for t in _load_tasks() if t["status"] == "pending"]


def get_all_tasks() -> list[dict]:
    return _load_tasks()


def update_task_status(task_id: str, status: str) -> bool:
    tasks = _load_tasks()
    for t in tasks:
        if t["task_id"] == task_id:
            t["status"] = status
            _save_tasks(tasks)
            return True
    return False