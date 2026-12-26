import hashlib
import threading
from contextlib import contextmanager

from extraction.schema import ExtractedInvoice
from observability.tracing import log_event, record_refusal, tracer
from storage import db
from storage.money import format_cents, to_cents

from . import approvals, mock_erp
from .approvals import Approval, ApprovalError

# Kept so two threads in one process queue up here rather than both waiting on SQLite's
# busy timeout. The real guarantee comes from the database transaction in posting_guard().
POSTING_LOCK = threading.RLock()


@contextmanager
def posting_guard():
    """Held around "check for duplicate -> post -> record as processed" by every caller
    that writes to the ERP (agent auto-post and human approval). The SQLite write
    transaction makes the three steps one unit across every server process, and rolls
    all of them back if any step fails."""
    with POSTING_LOCK, db.transaction():
        yield


def compute_idempotency_key(invoice: ExtractedInvoice) -> str:
    # Normalised the same way as the duplicate ledger (risk/duplicate_check.py), so
    # "ACME Supplies " and "acme supplies" are the same invoice to both guards.
    raw = (
        f"{invoice.vendor_name.strip().lower()}|"
        f"{invoice.invoice_number.strip().lower()}|"
        f"{format_cents(to_cents(invoice.grand_total))}"
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def post_invoice_to_erp(invoice: ExtractedInvoice, approval: Approval | None) -> dict:
    """Post an invoice to the ERP. The only accepted authorisation is a signed approval
    for exactly this invoice (erp/approvals.py); anything else is refused and audited."""
    idempotency_key = compute_idempotency_key(invoice)
    with tracer.start_as_current_span(
        "erp.post", attributes={"erp.idempotency_key": idempotency_key[:12]}
    ) as span:
        with posting_guard():
            # Verified inside the guard, so two requests can't both spend one approval.
            try:
                approvals.verify(approval, invoice)
            except ApprovalError as exc:
                record_refusal(
                    "erp_gateway",
                    exc.reason,
                    invoice_number=invoice.invoice_number,
                    approval_id=approval.approval_id if approval else None,
                )
                raise
            assert approval is not None
            span.set_attributes(
                {"erp.approval_id": approval.approval_id, "erp.approval.decision": approval.decision}
            )
            result = mock_erp.post_invoice(
                idempotency_key, invoice.model_dump(mode="json"), approval_id=approval.approval_id
            )
        span.set_attributes(
            {"erp.id": result["erp_id"], "erp.duplicate_write_prevented": result["duplicate_write_prevented"]}
        )
        log_event(
            "erp_gateway",
            "posted",
            erp_id=result["erp_id"],
            duplicate_write_prevented=result["duplicate_write_prevented"],
        )
        return result
