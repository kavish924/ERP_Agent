from erp import approvals, mock_erp
from erp.erp_gateway import compute_idempotency_key, post_invoice_to_erp
from extraction.schema import ExtractedInvoice


def _invoice(invoice_number="INV-TEST-1", grand_total=147.42):
    return ExtractedInvoice(
        vendor_name="Acme Office Supplies",
        invoice_number=invoice_number,
        subtotal=grand_total * 0.9,
        tax_total=grand_total * 0.1,
        grand_total=grand_total,
        extraction_model="test",
        source_document_hash="hash-erp-test",
    )


def test_unauthorized_write_is_refused():
    invoice = _invoice()
    try:
        post_invoice_to_erp(invoice, None)
        raise AssertionError("should have raised PermissionError")
    except PermissionError:
        pass


def test_idempotency_key_is_stable_for_same_invoice():
    invoice = _invoice()
    key1 = compute_idempotency_key(invoice)
    key2 = compute_idempotency_key(invoice)
    assert key1 == key2


def test_idempotency_key_differs_for_different_invoices():
    key1 = compute_idempotency_key(_invoice(invoice_number="INV-A"))
    key2 = compute_idempotency_key(_invoice(invoice_number="INV-B"))
    assert key1 != key2


def test_duplicate_submission_does_not_create_second_erp_record():
    invoice = _invoice(invoice_number="INV-DEDUP-TEST", grand_total=999.0)

    before_count = mock_erp.get_posted_count()

    result1 = post_invoice_to_erp(invoice, approvals.issue(invoice, "auto_post", "policy:test"))
    assert result1["duplicate_write_prevented"] is False

    result2 = post_invoice_to_erp(invoice, approvals.issue(invoice, "auto_post", "policy:test"))
    assert result2["duplicate_write_prevented"] is True
    assert result2["erp_id"] == result1["erp_id"]

    assert mock_erp.get_posted_count() == before_count + 1  # exactly one new record, not two


def test_posted_invoices_survive_a_restart():
    """The idempotency guard used to live in memory and was lost when the server restarted."""
    import sqlite3

    from storage import db

    invoice = _invoice(invoice_number="INV-RESTART", grand_total=50.0)
    first = post_invoice_to_erp(invoice, approvals.issue(invoice, "auto_post", "policy:test"))

    # The record is in the database file, keyed by the idempotency key...
    with sqlite3.connect(db.DB_PATH) as conn:
        row = conn.execute(
            "SELECT erp_id FROM erp_postings WHERE idempotency_key = ?", (compute_idempotency_key(invoice),)
        ).fetchone()
    assert row[0] == first["erp_id"]

    # ...and a later post (as a restarted server would make) reads it back from that file.
    second = post_invoice_to_erp(invoice, approvals.issue(invoice, "auto_post", "policy:test"))
    assert second["duplicate_write_prevented"] is True
    assert second["erp_id"] == first["erp_id"]


def test_idempotency_key_ignores_case_and_spacing():
    a = _invoice(invoice_number="INV-CASE")
    b = _invoice(invoice_number=" inv-case ")
    b.vendor_name = "ACME OFFICE SUPPLIES "
    assert compute_idempotency_key(a) == compute_idempotency_key(b)
