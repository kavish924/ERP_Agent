"""The SQLite storage layer: constraints, rollback, and guarantees across threads and
processes that the old JSON files and in-process lock couldn't give."""
import json
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api_server
from erp import mock_erp
from erp.erp_gateway import post_invoice_to_erp, posting_guard
from extraction.schema import ExtractedInvoice, InvoiceLine
from review import review_queue
from risk import duplicate_check
from storage import db

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _invoice(number="INV-DB-1", total=110.0):
    return ExtractedInvoice(
        vendor_name="Acme", invoice_number=number, subtotal=total - 10, tax_total=10.0, grand_total=total,
        line_items=[InvoiceLine(description="Widget", quantity=1, unit_price=total - 10, line_total=total - 10)],
        extraction_model="test", source_document_hash="h",
    )


def _count(table: str) -> int:
    with sqlite3.connect(db.DB_PATH) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_ledger_refuses_a_second_entry_for_the_same_invoice():
    invoice = _invoice()
    duplicate_check.record_processed(invoice)
    duplicate_check.record_processed(_invoice())  # same vendor, number and total
    assert _count("processed_invoices") == 1
    assert duplicate_check.check_duplicate(invoice)


def test_ledger_key_is_normalised_and_exact_to_the_cent():
    duplicate_check.record_processed(_invoice(total=147.42))
    shouted = _invoice(total=147.42)
    shouted.vendor_name, shouted.invoice_number = "  ACME ", "inv-db-1"
    assert duplicate_check.check_duplicate(shouted)
    assert not duplicate_check.check_duplicate(_invoice(total=147.43))


def test_failure_inside_the_guard_rolls_back_the_erp_write():
    invoice = _invoice("INV-ROLLBACK")
    with pytest.raises(RuntimeError):
        with posting_guard():
            post_invoice_to_erp(invoice, authorized=True)
            raise RuntimeError("crash between posting and recording")
    assert mock_erp.get_posted_count() == 0
    assert not duplicate_check.check_duplicate(invoice)


def test_two_reviewers_approving_at_once_post_exactly_once():
    task_id = review_queue.create_review_task(_invoice("INV-RACE"), "mismatch")
    barrier = threading.Barrier(2)
    outcomes = []

    def approve(reviewer):
        barrier.wait()
        try:
            outcomes.append(review_queue.approve_task(task_id, reviewer)["status"])
        except review_queue.ReviewError as exc:
            outcomes.append(exc.status)

    threads = [threading.Thread(target=approve, args=(name,)) for name in ("alice", "bob")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(outcomes, key=str) == [409, "approved"]
    assert mock_erp.get_posted_count() == 1


def test_failed_approval_leaves_the_task_pending(monkeypatch):
    task_id = review_queue.create_review_task(_invoice("INV-ERP-DOWN"), "mismatch")

    def erp_down(invoice, authorized):
        raise ConnectionError("ERP unavailable")
    monkeypatch.setattr("erp.erp_gateway.post_invoice_to_erp", erp_down)

    with pytest.raises(ConnectionError):
        review_queue.approve_task(task_id, "alice")
    assert review_queue.get_pending_tasks()[0]["task_id"] == task_id
    assert not duplicate_check.check_duplicate(_invoice("INV-ERP-DOWN"))


_POST_FROM_ANOTHER_PROCESS = """
import json, sys
from erp.erp_gateway import post_invoice_to_erp
from extraction.schema import ExtractedInvoice
inv = ExtractedInvoice(vendor_name="Acme", invoice_number="INV-MULTI", subtotal=100.0, tax_total=10.0,
                       grand_total=110.0, extraction_model="test", source_document_hash="h")
print(json.dumps(post_invoice_to_erp(inv, authorized=True)))
"""


def test_several_server_processes_posting_the_same_invoice_create_one_record():
    """What several uvicorn workers would do. The old threading lock only covered one
    process; the database's write lock covers them all."""
    env = {**__import__("os").environ, "APP_DB_PATH": str(db.DB_PATH), "PYTHONPATH": str(PROJECT_ROOT)}
    procs = [
        subprocess.Popen([sys.executable, "-c", _POST_FROM_ANOTHER_PROCESS], cwd=PROJECT_ROOT, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(4)
    ]
    results = []
    for p in procs:
        out, err = p.communicate(timeout=120)
        assert p.returncode == 0, err
        results.append(json.loads(out.strip().splitlines()[-1]))

    assert len({r["erp_id"] for r in results}) == 1
    assert sum(not r["duplicate_write_prevented"] for r in results) == 1
    assert mock_erp.get_posted_count() == 1


# --- model preloading at startup ---------------------------------------------

def test_models_load_once_at_startup(monkeypatch):
    calls = []
    monkeypatch.setattr(api_server, "_warm_models", lambda: calls.append("warm"))
    monkeypatch.delenv("WARM_MODELS", raising=False)
    with TestClient(api_server.app) as client:  # entering runs the lifespan
        assert calls == ["warm"]
        assert client.get("/api/health").status_code == 200


def test_startup_preload_can_be_switched_off(monkeypatch):
    calls = []
    monkeypatch.setattr(api_server, "_warm_models", lambda: calls.append("warm"))
    monkeypatch.setenv("WARM_MODELS", "0")
    with TestClient(api_server.app):
        pass
    assert calls == []


def test_a_failed_preload_does_not_stop_the_server(monkeypatch):
    def broken():
        raise OSError("model download failed")
    monkeypatch.setattr(api_server, "_warm_models", broken)
    monkeypatch.delenv("WARM_MODELS", raising=False)
    with TestClient(api_server.app) as client:
        assert client.get("/api/health").status_code == 200
