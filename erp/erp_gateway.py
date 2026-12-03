import hashlib
import threading

from extraction.schema import ExtractedInvoice
from . import mock_erp

# Held around "check for duplicate -> post -> record as processed" by every caller that
# writes to the ERP (agent auto-post and human approval), so those steps can't interleave.
# This covers one server process; running several workers would need a database lock.
POSTING_LOCK = threading.RLock()


def compute_idempotency_key(invoice: ExtractedInvoice) -> str:
    # Normalised the same way as the duplicate ledger (risk/duplicate_check.py), so
    # "ACME Supplies " and "acme supplies" are the same invoice to both guards.
    raw = (
        f"{invoice.vendor_name.strip().lower()}|"
        f"{invoice.invoice_number.strip().lower()}|"
        f"{round(invoice.grand_total, 2):.2f}"
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def post_invoice_to_erp(invoice: ExtractedInvoice, authorized: bool) -> dict:
    if not authorized:
        raise PermissionError("ERP write attempted without approval — refused")

    idempotency_key = compute_idempotency_key(invoice)
    with POSTING_LOCK:
        return mock_erp.post_invoice(idempotency_key, invoice.model_dump(mode="json"))
