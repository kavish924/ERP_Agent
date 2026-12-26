"""The duplicate ledger: every invoice that has been posted, keyed on normalised vendor,
invoice number and total. Stored in SQLite (storage/db.py) with a unique constraint on
that key, so a lookup is one indexed query and a double-record is refused by the
database itself."""

from storage import db
from storage.money import to_cents


def _invoice_key(invoice) -> tuple[str, str, int]:
    return (
        invoice.vendor_name.strip().lower(),
        invoice.invoice_number.strip().lower(),
        to_cents(invoice.grand_total),  # cents, so equality is exact
    )


def check_duplicate(invoice) -> bool:
    with db.transaction(write=False) as conn:
        row = conn.execute(
            "SELECT 1 FROM processed_invoices WHERE vendor_key = ? AND invoice_key = ? AND total_cents = ?",
            _invoice_key(invoice),
        ).fetchone()
    return row is not None


def record_processed(invoice) -> None:
    with db.transaction() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO processed_invoices (vendor_key, invoice_key, total_cents, source_document_hash) "
            "VALUES (?, ?, ?, ?)",
            (*_invoice_key(invoice), getattr(invoice, "source_document_hash", None)),
        )
