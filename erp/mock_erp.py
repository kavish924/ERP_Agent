"""Stand-in for a real ERP's invoice API. Posted invoices are saved to a JSON file, so
the idempotency guard (no second record for the same invoice) survives a restart."""
import json
from pathlib import Path

POSTED_INVOICES_PATH = Path(__file__).parent.parent / "data" / "erp_posted_invoices.json"


def _load() -> dict[str, dict]:
    if not POSTED_INVOICES_PATH.exists():
        return {}
    return json.loads(POSTED_INVOICES_PATH.read_text())


def _save(posted: dict[str, dict]) -> None:
    POSTED_INVOICES_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = POSTED_INVOICES_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(posted, indent=2))
    tmp.replace(POSTED_INVOICES_PATH)  # atomic: a crash mid-write can't corrupt the file


def post_invoice(idempotency_key: str, invoice_data: dict) -> dict:
    posted = _load()
    if idempotency_key in posted:
        return {**posted[idempotency_key], "duplicate_write_prevented": True}

    record = {"erp_id": f"MOCK-{len(posted) + 1:06d}", **invoice_data}
    posted[idempotency_key] = record
    _save(posted)
    return {**record, "duplicate_write_prevented": False}


def get_posted_count() -> int:
    return len(_load())


def get_all_posted() -> dict[str, dict]:
    return _load()
