from extraction.schema import ExtractedInvoice, InvoiceLine
from validation.validators import run_all_validators


def _sample_invoice(**overrides) -> ExtractedInvoice:
    defaults = dict(
        vendor_name="Acme Supplies",
        invoice_number="INV-001",
        subtotal=100.0,
        tax_total=10.0,
        grand_total=110.0,
        line_items=[InvoiceLine(description="Widget", quantity=10, unit_price=10.0, line_total=100.0)],
        extraction_model="donut-base-finetuned-cord-v2",
        field_confidences={"vendor_name": 0.95, "invoice_number": 0.9},
        source_document_hash="abc123",
    )
    defaults.update(overrides)
    return ExtractedInvoice(**defaults)


def test_valid_invoice_passes():
    invoice = _sample_invoice()
    result = run_all_validators(invoice)
    assert result.is_valid


def test_arithmetic_mismatch_fails():
    invoice = _sample_invoice(grand_total=999.0)
    result = run_all_validators(invoice)
    assert not result.is_valid
    assert any("grand_total" in e for e in result.errors)


def test_missing_vendor_fails():
    invoice = _sample_invoice(vendor_name="")
    result = run_all_validators(invoice)
    assert not result.is_valid
