from datetime import date

from pydantic import BaseModel, Field


class InvoiceLine(BaseModel):
    description: str
    quantity: float
    unit_price: float
    line_total: float
    sku: str | None = None


class ExtractedInvoice(BaseModel):
    vendor_name: str
    vendor_tax_id: str | None = None
    invoice_number: str
    invoice_date: date | None = None
    due_date: date | None = None
    currency: str = "USD"
    po_number: str | None = None
    subtotal: float
    tax_total: float
    grand_total: float
    line_items: list[InvoiceLine] = Field(default_factory=list)
    # Every other piece of text printed on the invoice (notes, terms, footers, stamps),
    # verbatim. Never used for posting; it's there so the injection scan sees all of it.
    other_text: str | None = None

    extraction_model: str
    field_confidences: dict[str, float] = Field(default_factory=dict)
    source_document_hash: str
