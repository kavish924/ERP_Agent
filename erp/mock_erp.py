"""Stand-in for a real ERP's invoice API. Postings live in the app's SQLite database
(storage/db.py), where a unique idempotency key means the same invoice can never be
recorded twice, even by two server processes at once, and survives restarts."""

import json

from storage import db


def post_invoice(idempotency_key: str, invoice_data: dict, approval_id: str | None = None) -> dict:
    with db.transaction() as conn:
        existing = conn.execute(
            "SELECT erp_id, invoice_json FROM erp_postings WHERE idempotency_key = ?", (idempotency_key,)
        ).fetchone()
        if existing:
            return {
                "erp_id": existing["erp_id"],
                **json.loads(existing["invoice_json"]),
                "duplicate_write_prevented": True,
            }

        # Inside a write transaction nobody else can insert between this read and the
        # insert below, so the next number is safe to take.
        next_seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM erp_postings").fetchone()[0]
        erp_id = f"MOCK-{next_seq:06d}"
        conn.execute(
            "INSERT INTO erp_postings (seq, idempotency_key, erp_id, invoice_json, approval_id) VALUES (?, ?, ?, ?, ?)",
            (next_seq, idempotency_key, erp_id, json.dumps(invoice_data), approval_id),
        )
    return {"erp_id": erp_id, **invoice_data, "duplicate_write_prevented": False}


def get_posted_count() -> int:
    with db.transaction(write=False) as conn:
        return conn.execute("SELECT COUNT(*) FROM erp_postings").fetchone()[0]


def get_all_posted() -> dict[str, dict]:
    with db.transaction(write=False) as conn:
        rows = conn.execute(
            "SELECT idempotency_key, erp_id, invoice_json FROM erp_postings ORDER BY seq"
        ).fetchall()
    return {r["idempotency_key"]: {"erp_id": r["erp_id"], **json.loads(r["invoice_json"])} for r in rows}
