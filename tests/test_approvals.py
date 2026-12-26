"""Signed approvals: the ERP gateway accepts nothing else, and the audit tables can only
grow."""

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from erp import approvals, mock_erp
from erp.approvals import ApprovalError
from erp.erp_gateway import post_invoice_to_erp
from extraction.schema import ExtractedInvoice
from storage import db


def _invoice(number="INV-APR-1", total=147.42):
    return ExtractedInvoice(
        vendor_name="Acme Office Supplies",
        invoice_number=number,
        subtotal=round(total / 1.08, 2),
        tax_total=round(total - total / 1.08, 2),
        grand_total=total,
        extraction_model="test",
        source_document_hash="hash-apr",
    )


def _refused(approval, invoice, reason):
    with pytest.raises(ApprovalError) as exc:
        post_invoice_to_erp(invoice, approval)
    assert exc.value.reason == reason
    assert mock_erp.get_posted_count() == 0


def test_a_valid_approval_posts_once_and_is_recorded_on_the_posting():
    invoice = _invoice()
    approval = approvals.issue(invoice, "auto_post", "policy:auto-process")
    result = post_invoice_to_erp(invoice, approval)
    assert result["duplicate_write_prevented"] is False
    with db.transaction(write=False) as conn:
        row = conn.execute("SELECT approval_id FROM erp_postings").fetchone()
        logged = conn.execute("SELECT decision, approver FROM approvals").fetchone()
    assert row["approval_id"] == approval.approval_id
    assert (logged["decision"], logged["approver"]) == ("auto_post", "policy:auto-process")


def test_no_approval_is_refused():
    _refused(None, _invoice(), "missing_approval")


def test_a_forged_signature_is_refused():
    invoice = _invoice()
    approval = approvals.issue(invoice, "auto_post", "policy:auto-process")
    _refused(replace(approval, signature="0" * 64), invoice, "bad_signature")


def test_an_edited_approval_is_refused():
    """Changing who approved it breaks the signature."""
    invoice = _invoice()
    approval = approvals.issue(invoice, "auto_post", "policy:auto-process")
    _refused(
        replace(approval, approver="reviewer:mallory", decision="human_approval"), invoice, "bad_signature"
    )


def test_an_invoice_changed_after_approval_is_refused():
    invoice = _invoice(total=147.42)
    approval = approvals.issue(invoice, "auto_post", "policy:auto-process")
    tampered = invoice.model_copy(update={"grand_total": 1470.42})
    _refused(approval, tampered, "invoice_mismatch")


def test_an_approval_for_another_invoice_is_refused():
    approval = approvals.issue(_invoice("INV-A"), "auto_post", "policy:auto-process")
    _refused(approval, _invoice("INV-B"), "invoice_mismatch")


def test_an_expired_approval_is_refused(monkeypatch):
    invoice = _invoice()
    approval = approvals.issue(invoice, "auto_post", "policy:auto-process")
    later = datetime.now(UTC) + timedelta(seconds=approvals.DEFAULT_MAX_AGE_SECONDS + 1)

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return later

    monkeypatch.setattr(approvals, "datetime", Later)
    _refused(approval, invoice, "expired")


def test_an_approval_authorises_one_write_only():
    invoice = _invoice()
    approval = approvals.issue(invoice, "auto_post", "policy:auto-process")
    post_invoice_to_erp(invoice, approval)
    with pytest.raises(ApprovalError) as exc:
        post_invoice_to_erp(invoice, approval)
    assert exc.value.reason == "approval_reused"
    assert mock_erp.get_posted_count() == 1


def test_a_correctly_signed_approval_missing_from_the_log_is_refused():
    """Signed with the right key but never written to the log (e.g. built by hand)."""
    invoice = _invoice()
    approval = approvals.issue(invoice, "auto_post", "policy:auto-process")
    ghost = replace(approval, approval_id="APR-ghost", signature="")
    ghost = replace(ghost, signature=approvals._sign(ghost))
    _refused(ghost, invoice, "unrecorded_approval")


def test_an_approval_signed_with_another_key_is_refused(monkeypatch):
    invoice = _invoice()
    monkeypatch.setenv("APPROVAL_SIGNING_KEY", "k" * 40)
    approval = approvals.issue(invoice, "auto_post", "policy:auto-process")
    monkeypatch.setenv("APPROVAL_SIGNING_KEY", "z" * 40)
    _refused(approval, invoice, "bad_signature")


@pytest.mark.parametrize(
    "decision, approver",
    [
        ("auto_post", "reviewer:alice"),
        ("human_approval", "policy:auto-process"),
        ("human_approval", "reviewer:"),
    ],
)
def test_approver_must_match_the_kind_of_decision(decision, approver):
    with pytest.raises(ValueError):
        approvals.issue(_invoice(), decision, approver)


def test_a_short_signing_key_is_rejected(monkeypatch):
    monkeypatch.setenv("APPROVAL_SIGNING_KEY", "short")
    with pytest.raises(RuntimeError):
        approvals.issue(_invoice(), "auto_post", "policy:auto-process")


def test_a_failed_post_rolls_the_approval_back(monkeypatch):
    """Issued inside the posting guard: if the write fails, no orphan approval stays."""
    from erp import erp_gateway

    invoice = _invoice()

    def erp_down(*args, **kwargs):
        raise ConnectionError("ERP unavailable")

    monkeypatch.setattr(erp_gateway.mock_erp, "post_invoice", erp_down)
    with pytest.raises(ConnectionError), erp_gateway.posting_guard():
        post_invoice_to_erp(invoice, approvals.issue(invoice, "auto_post", "policy:auto-process"))
    with db.transaction(write=False) as conn:
        assert conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0] == 0


@pytest.mark.parametrize("table", db.APPEND_ONLY_TABLES)
def test_audit_tables_refuse_updates_and_deletes(table):
    invoice = _invoice()
    post_invoice_to_erp(invoice, approvals.issue(invoice, "auto_post", "policy:auto-process"))
    from observability import decisions

    decisions.record_events([{"stage": "s", "event": "e"}])
    decisions.record(
        correlation_id="c",
        trace_id="t",
        outcome="auto_posted",
        stats={"seconds": 1, "gemini_calls": 1, "input_tokens": 1, "output_tokens": 1},
    )
    with db.transaction() as c:
        c.execute(
            "INSERT INTO vendor_clarifications (draft_id, document_hash, vendor_name, invoice_number, "
            "missing_json, subject, body) VALUES ('DRAFT-1', 'h', 'v', 'n', '[]', 's', 'b')"
        )
    conn = sqlite3.connect(db.DB_PATH)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(f"DELETE FROM {table}")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute(f"UPDATE {table} SET rowid = rowid")
    finally:
        conn.close()


def test_an_existing_database_gains_the_approval_column(tmp_path, monkeypatch):
    """Databases created before approvals existed get the new column and triggers."""
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(
        "CREATE TABLE erp_postings (seq INTEGER PRIMARY KEY AUTOINCREMENT, idempotency_key TEXT NOT NULL UNIQUE, "
        "erp_id TEXT NOT NULL UNIQUE, invoice_json TEXT NOT NULL, posted_at TEXT NOT NULL DEFAULT '');"
        "INSERT INTO erp_postings (idempotency_key, erp_id, invoice_json) VALUES ('k', 'MOCK-000001', '{}');"
    )
    old.commit()
    old.close()
    monkeypatch.setattr(db, "DB_PATH", path)

    invoice = _invoice("INV-AFTER-UPGRADE")
    result = post_invoice_to_erp(invoice, approvals.issue(invoice, "auto_post", "policy:auto-process"))
    assert result["erp_id"] == "MOCK-000002"
    with db.transaction(write=False) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(erp_postings)")}
    assert "approval_id" in cols
