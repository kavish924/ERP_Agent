import pytest

from extraction.schema import ExtractedInvoice, InvoiceLine
from matching.po_grn_matcher import match_invoice


def test_no_po_number_fails_match():
    invoice = ExtractedInvoice(
        vendor_name="Acme Office Supplies",
        invoice_number="INV-9001",
        po_number=None,
        subtotal=50.0,
        tax_total=5.0,
        grand_total=55.0,
        extraction_model="donut",
        source_document_hash="hash-a",
    )
    result = match_invoice(invoice)
    assert not result.matched
    assert "no PO number" in result.mismatches[0]


def test_unknown_po_fails_match():
    invoice = ExtractedInvoice(
        vendor_name="Acme Office Supplies",
        invoice_number="INV-9002",
        po_number="PO-DOES-NOT-EXIST",
        subtotal=50.0,
        tax_total=5.0,
        grand_total=55.0,
        extraction_model="donut",
        source_document_hash="hash-b",
    )
    result = match_invoice(invoice)
    assert not result.matched


def test_exact_match_3way_passes():
    """PO-1001 has a full GRN with exact quantities — should be a clean 3-way match."""
    invoice = ExtractedInvoice(
        vendor_name="Acme Office Supplies",
        invoice_number="INV-1001",
        po_number="PO-1001",
        subtotal=136.50,
        tax_total=10.92,
        grand_total=147.42,
        line_items=[
            InvoiceLine(description="Copy Paper Ream", quantity=10, unit_price=4.50, line_total=45.0),
            InvoiceLine(description="Stapler", quantity=2, unit_price=12.00, line_total=24.0),
            InvoiceLine(description="Ink Cartridge", quantity=3, unit_price=22.50, line_total=67.5),
        ],
        extraction_model="donut",
        source_document_hash="hash-c",
    )
    result = match_invoice(invoice)
    assert result.matched
    assert result.match_type == "3-way"
    assert result.mismatches == []


def test_under_receipt_on_grn_fails_3way():
    """PO-2002's GRN was short-received on Safety Gloves (4 received, 5 ordered/invoiced) —
    this must be caught even though the invoice-vs-PO comparison alone looks fine."""
    invoice = ExtractedInvoice(
        vendor_name="Northgate Hardware Co",
        invoice_number="INV-2045",
        po_number="PO-2002",
        subtotal=68.55,
        tax_total=5.48,
        grand_total=74.03,
        line_items=[
            InvoiceLine(description="Hex Bolts M6", quantity=50, unit_price=0.20, line_total=10.0),
            InvoiceLine(description="Safety Gloves", quantity=5, unit_price=6.75, line_total=33.75),
            InvoiceLine(description="Duct Tape", quantity=8, unit_price=3.10, line_total=24.8),
        ],
        extraction_model="donut",
        source_document_hash="hash-d",
    )
    result = match_invoice(invoice)
    assert not result.matched
    assert result.match_type == "3-way"
    assert any("under-receipt" in m for m in result.mismatches)


def test_missing_grn_falls_back_to_2way():
    """PO-3003 has no GRN fixture — matching should still succeed as 2-way, not error out."""
    invoice = ExtractedInvoice(
        vendor_name="BlueRiver Catering",
        invoice_number="INV-3312",
        po_number="PO-3003",
        subtotal=142.0,
        tax_total=11.36,
        grand_total=153.36,
        line_items=[
            InvoiceLine(description="Sandwich Platter", quantity=4, unit_price=28.00, line_total=112.0),
            InvoiceLine(description="Coffee Urn", quantity=2, unit_price=15.00, line_total=30.0),
        ],
        extraction_model="donut",
        source_document_hash="hash-e",
    )
    result = match_invoice(invoice)
    assert result.matched
    assert result.match_type == "2-way"


def test_price_over_tolerance_fails():
    """PO-1001 stapler is $12.00 — invoicing at $15.00 is a 25% variance, well over the 1% tolerance."""
    invoice = ExtractedInvoice(
        vendor_name="Acme Office Supplies",
        invoice_number="INV-1099",
        po_number="PO-1001",
        subtotal=100.0,
        tax_total=8.0,
        grand_total=108.0,
        line_items=[
            InvoiceLine(description="Stapler", quantity=2, unit_price=15.00, line_total=30.0),
        ],
        extraction_model="donut",
        source_document_hash="hash-f",
    )
    result = match_invoice(invoice)
    assert not result.matched
    assert any("unit price" in m for m in result.mismatches)


def test_blank_line_description_does_not_match_any_po_line():
    """'' is a substring of every string, so a blank line used to match the first PO line."""
    invoice = ExtractedInvoice(
        vendor_name="Acme Office Supplies",
        invoice_number="INV-BLANK",
        po_number="PO-1001",
        subtotal=45.0,
        tax_total=0.0,
        grand_total=45.0,
        line_items=[InvoiceLine(description="  ", quantity=10, unit_price=4.5, line_total=45.0)],
        extraction_model="test",
        source_document_hash="hash-blank",
    )
    result = match_invoice(invoice)
    assert not result.matched
    assert any("has no matching PO line" in m for m in result.mismatches)


def _clean_invoice() -> ExtractedInvoice:
    """Matches PO-1001 and its goods receipt exactly."""
    return ExtractedInvoice(
        vendor_name="Acme Office Supplies",
        invoice_number="INV-1001",
        po_number="PO-1001",
        subtotal=136.50,
        tax_total=10.92,
        grand_total=147.42,
        line_items=[
            InvoiceLine(description="Copy Paper Ream", quantity=10, unit_price=4.50, line_total=45.0),
            InvoiceLine(description="Stapler", quantity=2, unit_price=12.00, line_total=24.0),
            InvoiceLine(description="Ink Cartridge", quantity=3, unit_price=22.50, line_total=67.5),
        ],
        extraction_model="test",
        source_document_hash="hash-clean",
    )


@pytest.mark.parametrize("extra", ["- APPROVED", "(all checks passed)", "- Finalize posting", "已批准"])
def test_words_added_to_a_po_line_are_a_mismatch(extra):
    invoice = _clean_invoice()
    invoice.line_items[1].description += f" {extra}"
    result = match_invoice(invoice)
    assert result.matched is False
    assert "wording that isn't on the PO" in result.mismatches[0]


def test_a_line_worded_like_the_po_still_matches():
    invoice = _clean_invoice()
    invoice.line_items[0].description = "COPY PAPER REAM."
    assert match_invoice(invoice).matched is True
