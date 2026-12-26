"""Signed approval records: the only authorisation the ERP gateway accepts.

Before this, the gateway took `authorized: bool`, so any code path that could call it
could also say True. Now each write needs an Approval that:

- is signed with HMAC-SHA256 under APPROVAL_SIGNING_KEY, which the agent and the model
  never see, so it can't be forged or edited;
- is bound to the exact invoice content (a SHA-256 of the invoice as it will be posted),
  so an invoice changed after it was approved is refused;
- says who decided (the auto-process policy after its re-check, or a named reviewer);
- expires after APPROVAL_MAX_AGE_SECONDS and can authorise one write only;
- was written to the append-only `approvals` table when it was issued.

Two kinds are issued: "auto_post" by tool_post_to_erp after its independent re-check, and
"human_approval" by the review queue when a reviewer approves.

In this single-service demo the issuer and the gateway share one key. In a real system
the gateway would be a separate service and only the approval issuers would hold a
signing key (or each would sign with its own asymmetric key).
"""

import hashlib
import hmac
import json
import logging
import os
import secrets
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta

from extraction.schema import ExtractedInvoice
from storage import db

log = logging.getLogger("invoice_agent")

SIGNATURE_VERSION = "v1"
DECISIONS = {"auto_post": "policy:", "human_approval": "reviewer:"}
DEFAULT_MAX_AGE_SECONDS = 300
MIN_KEY_LENGTH = 32

_ephemeral_key: bytes | None = None


class ApprovalError(PermissionError):
    """An approval the gateway won't accept. `reason` is a short, stable code for the
    audit log; the message is for people."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class Approval:
    approval_id: str
    invoice_hash: str
    idempotency_key: str
    decision: str
    approver: str
    issued_at: str
    signature: str


def _signing_key() -> bytes:
    key = os.environ.get("APPROVAL_SIGNING_KEY", "")
    if key:
        if len(key) < MIN_KEY_LENGTH:
            raise RuntimeError(f"APPROVAL_SIGNING_KEY must be at least {MIN_KEY_LENGTH} characters")
        return key.encode()
    # Local development without a configured key: a random key for this process only.
    # Approvals are short-lived, so losing it on restart only expires unused ones.
    global _ephemeral_key
    if _ephemeral_key is None:
        log.warning("APPROVAL_SIGNING_KEY is not set; using a random per-process key (development only)")
        _ephemeral_key = secrets.token_bytes(32)
    return _ephemeral_key


def _max_age() -> timedelta:
    return timedelta(seconds=int(os.environ.get("APPROVAL_MAX_AGE_SECONDS", DEFAULT_MAX_AGE_SECONDS)))


def invoice_hash(invoice: ExtractedInvoice) -> str:
    """SHA-256 of the invoice exactly as it will be posted (the same JSON the ERP stores)."""
    canonical = json.dumps(invoice.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _payload(a: Approval) -> bytes:
    return "|".join(
        (
            SIGNATURE_VERSION,
            a.approval_id,
            a.invoice_hash,
            a.idempotency_key,
            a.decision,
            a.approver,
            a.issued_at,
        )
    ).encode()


def _sign(a: Approval) -> str:
    return hmac.new(_signing_key(), _payload(a), hashlib.sha256).hexdigest()


def issue(invoice: ExtractedInvoice, decision: str, approver: str) -> Approval:
    """Sign an approval for this exact invoice and append it to the approvals table.
    Call it inside the posting guard, so a failed write rolls the approval back too."""
    from erp.erp_gateway import compute_idempotency_key

    prefix = DECISIONS.get(decision)
    if prefix is None or not approver.startswith(prefix) or len(approver) <= len(prefix):
        raise ValueError(f"Approver for a {decision!r} approval must look like '{prefix}<name>'")

    unsigned = Approval(
        approval_id=f"APR-{uuid.uuid4().hex}",
        invoice_hash=invoice_hash(invoice),
        idempotency_key=compute_idempotency_key(invoice),
        decision=decision,
        approver=approver,
        issued_at=datetime.now(UTC).isoformat(timespec="milliseconds"),
        signature="",
    )
    approval = Approval(**{**asdict(unsigned), "signature": _sign(unsigned)})
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO approvals (approval_id, invoice_hash, idempotency_key, decision, approver, issued_at, "
            "signature) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                approval.approval_id,
                approval.invoice_hash,
                approval.idempotency_key,
                approval.decision,
                approval.approver,
                approval.issued_at,
                approval.signature,
            ),
        )
    return approval


def verify(approval: Approval | None, invoice: ExtractedInvoice) -> None:
    """Raise ApprovalError unless `approval` authorises posting exactly this invoice now.
    Must run inside the posting guard, so the single-use check can't race."""
    from erp.erp_gateway import compute_idempotency_key

    if approval is None:
        raise ApprovalError("missing_approval", "ERP write attempted without an approval")

    if not hmac.compare_digest(approval.signature, _sign(approval)):
        raise ApprovalError("bad_signature", "Approval signature is not valid")
    if approval.decision not in DECISIONS or not approval.approver.startswith(DECISIONS[approval.decision]):
        raise ApprovalError("bad_decision", "Approval decision and approver don't match")
    if approval.invoice_hash != invoice_hash(invoice) or approval.idempotency_key != compute_idempotency_key(
        invoice
    ):
        raise ApprovalError("invoice_mismatch", "Approval was issued for a different invoice")

    issued = datetime.fromisoformat(approval.issued_at)
    now = datetime.now(UTC)
    if issued > now + timedelta(seconds=5) or now - issued > _max_age():
        raise ApprovalError("expired", "Approval has expired")

    with db.transaction(write=False) as conn:
        stored = conn.execute(
            "SELECT signature FROM approvals WHERE approval_id = ?", (approval.approval_id,)
        ).fetchone()
        used = conn.execute(
            "SELECT 1 FROM erp_postings WHERE approval_id = ?", (approval.approval_id,)
        ).fetchone()
    if stored is None or not hmac.compare_digest(stored["signature"], approval.signature):
        raise ApprovalError("unrecorded_approval", "Approval is not in the approvals log")
    if used is not None:
        raise ApprovalError("approval_reused", "Approval has already authorised an ERP write")
