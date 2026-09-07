import hashlib

from extraction.schema import ExtractedInvoice
from . import mock_erp


def compute_idempotency_key(invoice: ExtractedInvoice) -> str:
    raw = f"{invoice.vendor_name}|{invoice.invoice_number}|{invoice.grand_total}"
    return hashlib.sha256(raw.encode()).hexdigest()


def post_invoice_to_erp(invoice: ExtractedInvoice, authorized: bool) -> dict:
    if not authorized:
        raise PermissionError("ERP write attempted without approval — refused")

    idempotency_key = compute_idempotency_key(invoice)
    return mock_erp.post_invoice(idempotency_key, invoice.model_dump(mode="json"))