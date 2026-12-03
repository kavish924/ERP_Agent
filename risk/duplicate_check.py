import json
from pathlib import Path

PROCESSED_INVOICES_PATH = Path(__file__).parent.parent / "data" / "processed_invoices.json"


def _load_processed() -> list[dict]:
    if not PROCESSED_INVOICES_PATH.exists():
        return []
    return json.loads(PROCESSED_INVOICES_PATH.read_text())


def _save_processed(records: list[dict]) -> None:
    PROCESSED_INVOICES_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PROCESSED_INVOICES_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(records, indent=2))
    tmp.replace(PROCESSED_INVOICES_PATH)  # atomic: a crash mid-write can't corrupt the ledger


def _invoice_key(invoice) -> tuple:
    return (
        invoice.vendor_name.strip().lower(),
        invoice.invoice_number.strip().lower(),
        round(invoice.grand_total, 2),
    )


def check_duplicate(invoice) -> bool:
    processed = _load_processed()
    key = _invoice_key(invoice)
    existing_keys = {(r["vendor_name"], r["invoice_number"], r["grand_total"]) for r in processed}
    return key in existing_keys


def record_processed(invoice) -> None:
    processed = _load_processed()
    vendor_name, invoice_number, grand_total = _invoice_key(invoice)
    processed.append({
        "vendor_name": vendor_name,
        "invoice_number": invoice_number,
        "grand_total": grand_total,
        "source_document_hash": invoice.source_document_hash,
    })
    _save_processed(processed)