
from review import review_queue


class _FakeInvoice:
    vendor_name = "Test Vendor"
    invoice_number = "INV-Q1"
    grand_total = 250.0


def test_create_and_get_pending(tmp_path, monkeypatch):
    monkeypatch.setattr(review_queue, "REVIEW_TASKS_PATH", tmp_path / "review_tasks.json")

    task_id = review_queue.create_review_task(_FakeInvoice(), "no PO number")
    assert task_id.startswith("REVIEW-")

    pending = review_queue.get_pending_tasks()
    assert len(pending) == 1
    assert pending[0]["task_id"] == task_id
    assert pending[0]["reason"] == "no PO number"


def test_update_task_status(tmp_path, monkeypatch):
    monkeypatch.setattr(review_queue, "REVIEW_TASKS_PATH", tmp_path / "review_tasks.json")

    task_id = review_queue.create_review_task(_FakeInvoice(), "mismatch")
    assert review_queue.update_task_status(task_id, "approved") is True
    assert review_queue.get_pending_tasks() == []
    assert review_queue.get_all_tasks()[0]["status"] == "approved"


def test_update_unknown_task_returns_false(tmp_path, monkeypatch):
    monkeypatch.setattr(review_queue, "REVIEW_TASKS_PATH", tmp_path / "review_tasks.json")
    assert review_queue.update_task_status("REVIEW-doesnotexist", "approved") is False