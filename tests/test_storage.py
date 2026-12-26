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
from erp import approvals, mock_erp
from erp.erp_gateway import post_invoice_to_erp, posting_guard
from extraction.schema import ExtractedInvoice, InvoiceLine
from review import review_queue
from risk import duplicate_check
from storage import db

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _invoice(number="INV-DB-1", total=110.0):
    return ExtractedInvoice(
        vendor_name="Acme",
        invoice_number=number,
        subtotal=total - 10,
        tax_total=10.0,
        grand_total=total,
        line_items=[
            InvoiceLine(description="Widget", quantity=1, unit_price=total - 10, line_total=total - 10)
        ],
        extraction_model="test",
        source_document_hash="h",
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
            post_invoice_to_erp(invoice, approvals.issue(invoice, "auto_post", "policy:test"))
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

    def erp_down(invoice, approval):
        raise ConnectionError("ERP unavailable")

    monkeypatch.setattr("erp.erp_gateway.post_invoice_to_erp", erp_down)

    with pytest.raises(ConnectionError):
        review_queue.approve_task(task_id, "alice")
    assert review_queue.get_pending_tasks()[0]["task_id"] == task_id
    assert not duplicate_check.check_duplicate(_invoice("INV-ERP-DOWN"))


_POST_FROM_ANOTHER_PROCESS = """
import json, sys
from erp import approvals
from erp.erp_gateway import post_invoice_to_erp
from extraction.schema import ExtractedInvoice
inv = ExtractedInvoice(vendor_name="Acme", invoice_number="INV-MULTI", subtotal=100.0, tax_total=10.0,
                       grand_total=110.0, extraction_model="test", source_document_hash="h")
print(json.dumps(post_invoice_to_erp(inv, approvals.issue(inv, "auto_post", "policy:test"))))
"""


def test_several_server_processes_posting_the_same_invoice_create_one_record():
    """What several uvicorn workers would do. The old threading lock only covered one
    process; the database's write lock covers them all."""
    env = {**__import__("os").environ, "APP_DB_PATH": str(db.DB_PATH), "PYTHONPATH": str(PROJECT_ROOT)}
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _POST_FROM_ANOTHER_PROCESS],
            cwd=PROJECT_ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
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


# --- import of the pre-SQLite JSON files --------------------------------------------


def _fresh_db(monkeypatch, tmp_path):
    """Point at a database file that hasn't been opened yet, beside the legacy files."""
    state = tmp_path / "legacy"
    state.mkdir()
    monkeypatch.setattr(db, "DB_PATH", state / "app.db")
    monkeypatch.delenv("LEGACY_DATA_DIR", raising=False)
    return state


def test_json_state_from_before_sqlite_is_imported_once(monkeypatch, tmp_path):
    state = _fresh_db(monkeypatch, tmp_path)
    old = _invoice("INV-OLD", total=147.42)
    (state / "processed_invoices.json").write_text(
        json.dumps(
            [
                {
                    "vendor_name": "acme",
                    "invoice_number": "inv-old",
                    "grand_total": 147.42,
                    "source_document_hash": "h",
                },
            ]
        )
    )
    from erp.erp_gateway import compute_idempotency_key

    key = compute_idempotency_key(old)
    (state / "erp_posted_invoices.json").write_text(
        json.dumps(
            {
                key: {"erp_id": "MOCK-000007", **old.model_dump(mode="json")},
            }
        )
    )
    (state / "review_tasks.json").write_text(
        json.dumps(
            [
                {
                    "task_id": "REVIEW-old00001",
                    "vendor_name": "Acme",
                    "invoice_number": "INV-Q",
                    "po_number": None,
                    "grand_total": 250.0,
                    "reason": "no PO number",
                    "status": "pending",
                    "invoice": _invoice("INV-Q", total=250.0).model_dump(mode="json"),
                },
            ]
        )
    )

    assert duplicate_check.check_duplicate(old)
    assert [t["task_id"] for t in review_queue.get_pending_tasks()] == ["REVIEW-old00001"]
    # Posting the old invoice again returns the old ERP record instead of a new one.
    again = post_invoice_to_erp(old, approvals.issue(old, "auto_post", "policy:test"))
    assert again == {**again, "erp_id": "MOCK-000007", "duplicate_write_prevented": True}
    # A new posting continues the old numbering.
    assert (
        post_invoice_to_erp(
            _invoice("INV-NEW"), approvals.issue(_invoice("INV-NEW"), "auto_post", "policy:test")
        )["erp_id"]
        == "MOCK-000008"
    )
    # The old task can still be approved from the invoice stored with it.
    assert review_queue.approve_task("REVIEW-old00001", "alice")["status"] == "approved"

    assert sorted(p.name for p in state.glob("*.json*")) == [
        "erp_posted_invoices.json.imported",
        "processed_invoices.json.imported",
        "review_tasks.json.imported",
    ]


def test_legacy_import_never_overwrites_existing_rows(monkeypatch, tmp_path):
    state = _fresh_db(monkeypatch, tmp_path)
    duplicate_check.record_processed(_invoice("INV-SQLITE"))  # creates the db, no legacy files yet
    (state / "processed_invoices.json").write_text(
        json.dumps(
            [
                {"vendor_name": "acme", "invoice_number": "inv-legacy", "grand_total": 110.0},
            ]
        )
    )
    db._initialised.discard(str(db.DB_PATH))  # as on the next server start

    assert not duplicate_check.check_duplicate(_invoice("INV-LEGACY"))
    assert _count("processed_invoices") == 1


# --- auto-post holds the write lock only for the duplicate re-check -------------------


def test_auto_post_assesses_before_taking_the_write_lock(monkeypatch, invoice_image):
    from agents import adk_tools
    from tests.test_full_workflow import _clean_invoice, _use_invoice

    _use_invoice(monkeypatch, _clean_invoice(invoice_number="INV-LOCK"))
    real_assess = adk_tools._assess
    held = []

    def assess(invoice):
        held.append(getattr(db._local, "conn", None) is not None)
        return real_assess(invoice)

    monkeypatch.setattr(adk_tools, "_assess", assess)

    adk_tools.tool_post_to_erp(invoice_image)
    assert held == [False]


def test_auto_post_refuses_an_invoice_posted_while_it_was_assessed(monkeypatch, invoice_image):
    from agents import adk_tools
    from tests.test_full_workflow import _clean_invoice, _use_invoice

    invoice = _clean_invoice(invoice_number="INV-SNEAK")
    _use_invoice(monkeypatch, invoice)
    real_assess = adk_tools._assess

    def assess_then_someone_else_posts(inv):
        result = real_assess(inv)
        with posting_guard():
            post_invoice_to_erp(invoice, approvals.issue(invoice, "auto_post", "policy:test"))
            duplicate_check.record_processed(invoice)
        return result

    monkeypatch.setattr(adk_tools, "_assess", assess_then_someone_else_posts)

    with pytest.raises(PermissionError, match="another request"):
        adk_tools.tool_post_to_erp(invoice_image)
    assert mock_erp.get_posted_count() == 1


# --- review findings: nesting, deleted file, one rounding rule -----------------------


def test_a_write_cannot_join_a_read_only_transaction():
    with db.transaction(write=False):
        with pytest.raises(RuntimeError, match="read-only"):
            with db.transaction():
                pass
    # Reads inside writes are fine, and the flag resets afterwards.
    with db.transaction():
        with db.transaction(write=False):
            pass
    duplicate_check.record_processed(_invoice("INV-AFTER-NESTING"))
    assert _count("processed_invoices") == 1


def test_a_database_deleted_while_running_gets_its_tables_back():
    duplicate_check.record_processed(_invoice("INV-BEFORE"))
    Path(db.DB_PATH).unlink()
    for suffix in ("-wal", "-shm"):
        Path(f"{db.DB_PATH}{suffix}").unlink(missing_ok=True)

    assert not duplicate_check.check_duplicate(_invoice("INV-BEFORE"))
    duplicate_check.record_processed(_invoice("INV-AFTER"))
    assert _count("processed_invoices") == 1


@pytest.mark.parametrize("total", [10.075, 2.675, 1.005, 0.125, 147.42])
def test_ledger_and_erp_key_agree_on_half_cent_totals(total):
    from erp.erp_gateway import compute_idempotency_key
    from storage.money import format_cents, to_cents

    first, second = _invoice("INV-HALF", total=total), _invoice("INV-HALF", total=total + 1e-9)
    assert duplicate_check._invoice_key(first) == duplicate_check._invoice_key(second)
    assert compute_idempotency_key(first) == compute_idempotency_key(second)
    # Half a cent rounds up, as on a printed invoice, for both guards.
    assert duplicate_check._invoice_key(first)[2] == to_cents(total)
    assert format_cents(to_cents(total)) == f"{to_cents(total) // 100}.{to_cents(total) % 100:02d}"
