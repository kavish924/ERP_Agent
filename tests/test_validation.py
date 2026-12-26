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


def test_line_total_not_matching_qty_times_price_fails():
    invoice = _sample_invoice(
        line_items=[InvoiceLine(description="Widget", quantity=10, unit_price=10.0, line_total=120.0)],
        subtotal=120.0,
        grand_total=130.0,
    )
    result = run_all_validators(invoice)
    assert not result.is_valid
    assert any("10.0 x 10.0" in e for e in result.errors)


def test_line_items_not_summing_to_printed_subtotal_fails():
    invoice = _sample_invoice(subtotal=90.0, grand_total=100.0)
    result = run_all_validators(invoice)
    assert any("does not match subtotal" in e for e in result.errors)


def test_negative_tax_fails():
    # This used to pass: the extractor set tax = grand_total - subtotal, hiding the error.
    invoice = _sample_invoice(tax_total=-10.0, grand_total=90.0)
    result = run_all_validators(invoice)
    assert any("tax_total is negative" in e for e in result.errors)


def test_missing_grand_total_fails():
    invoice = _sample_invoice(grand_total=0.0, tax_total=0.0, subtotal=100.0)
    result = run_all_validators(invoice)
    assert any("grand_total must be positive" in e for e in result.errors)


def test_extractor_keeps_printed_totals(monkeypatch, tmp_path):
    """The extractor must not overwrite the printed totals with values derived from
    the line items, or the arithmetic checks above can never fail on real invoices."""
    from extraction import gemini_extractor

    image = tmp_path / "inv.png"
    image.write_bytes(b"fake")
    raw = (
        '{"vendor_name": "V", "invoice_number": "1", "subtotal": 90, "tax_total": 5, '
        '"grand_total": 120, "line_items": [{"description": "W", "quantity": 10, '
        '"unit_price": 10, "line_total": 100}]}'
    )

    class _Client:
        models = None

        def __init__(self):
            self.models = self

        def generate_content(self, model, contents):
            return type("R", (), {"text": raw})()

    monkeypatch.setattr(gemini_extractor, "_get_client", lambda: _Client())
    invoice = gemini_extractor.extract_invoice(str(image))
    assert (invoice.subtotal, invoice.tax_total, invoice.grand_total) == (90.0, 5.0, 120.0)
    assert not run_all_validators(invoice).is_valid
