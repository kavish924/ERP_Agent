"""Read-only lookups the agent can choose to make while investigating an invoice. The
same functions back the MCP server (mcp_server.py), so nothing here may write.

Inputs come from the model (and, over MCP, from any client), so each one is validated
and every answer is capped in size."""

import re

from matching.mock_data import get_grn, get_po
from observability.tracing import log_event
from storage import db

PO_PATTERN = re.compile(r"^PO-[A-Z0-9-]{1,20}$")
MAX_VENDOR_NAME = 120
RECENT_LIMIT = 5


def _clean_po(po_number: str) -> str | None:
    po = (po_number or "").strip().upper()
    return po if PO_PATTERN.match(po) else None


def _vendor_key(vendor_name: str) -> str:
    return re.sub(r"\s+", " ", (vendor_name or "").strip().lower())


def get_po_details(po_number: str) -> dict:
    """The purchase order's vendor and ordered lines (SKU, description, quantity, unit
    price), or found=False."""
    po = _clean_po(po_number)
    if po is None:
        log_event("investigation", "bad_input", tool="get_po_details")
        return {"found": False, "error": "PO numbers look like PO-1234"}
    record = get_po(po)
    log_event("investigation", "po_lookup", po_number=po, found=record is not None)
    if record is None:
        return {"found": False, "po_number": po}
    return {"found": True, **record.model_dump()}


def get_grn_details(po_number: str) -> dict:
    """What the warehouse has received against a PO (SKU and quantity received), or
    received=False when nothing has been booked in yet."""
    po = _clean_po(po_number)
    if po is None:
        log_event("investigation", "bad_input", tool="get_grn_details")
        return {"received": False, "error": "PO numbers look like PO-1234"}
    record = get_grn(po)
    log_event("investigation", "grn_lookup", po_number=po, received=record is not None)
    if record is None:
        return {"received": False, "po_number": po}
    return {"received": True, **record.model_dump()}


def lookup_vendor_history(vendor_name: str) -> dict:
    """How this vendor's past invoices went: how many were posted, escalated or refused,
    typical and largest totals, the most recent invoice numbers, and recent review
    reasons."""
    if not vendor_name or len(vendor_name) > MAX_VENDOR_NAME:
        log_event("investigation", "bad_input", tool="lookup_vendor_history")
        return {"error": f"Give a vendor name of 1-{MAX_VENDOR_NAME} characters"}
    key = _vendor_key(vendor_name)
    posted_vendor = "lower(trim(json_extract(invoice_json, '$.vendor_name')))"
    with db.transaction(write=False) as conn:
        posted = conn.execute(
            "SELECT json_extract(invoice_json, '$.invoice_number') AS invoice_number, "
            "json_extract(invoice_json, '$.grand_total') AS grand_total, posted_at "
            f"FROM erp_postings WHERE {posted_vendor} = ? "
            "ORDER BY seq DESC",
            (key,),
        ).fetchall()
        outcomes = conn.execute(
            "SELECT outcome, COUNT(*) AS n FROM decisions WHERE lower(trim(vendor)) = ? GROUP BY outcome",
            (key,),
        ).fetchall()
        reviews = conn.execute(
            "SELECT invoice_number, grand_total, status, reason, created_at FROM review_tasks "
            "WHERE lower(trim(vendor_name)) = ? ORDER BY created_at DESC LIMIT ?",
            (key, RECENT_LIMIT),
        ).fetchall()

    totals = [r["grand_total"] for r in posted if r["grand_total"] is not None]
    result = {
        "vendor": vendor_name.strip(),
        "known_vendor": bool(posted or outcomes or reviews),
        "invoices_posted": len(posted),
        "outcomes": {r["outcome"]: r["n"] for r in outcomes},
        "average_posted_total": round(sum(totals) / len(totals), 2) if totals else None,
        "largest_posted_total": max(totals) if totals else None,
        "recent_posted": [
            {
                "invoice_number": r["invoice_number"],
                "grand_total": r["grand_total"],
                "posted_at": r["posted_at"],
            }
            for r in posted[:RECENT_LIMIT]
        ],
        "recent_reviews": [
            {
                "invoice_number": r["invoice_number"],
                "grand_total": r["grand_total"],
                "status": r["status"],
                "reason": (r["reason"] or "")[:200],
            }
            for r in reviews
        ],
    }
    log_event("investigation", "vendor_history", known_vendor=result["known_vendor"], posted=len(posted))
    return result


MAX_QUESTION = 500


def search_policy(question: str) -> dict:
    """The AP policy passages most relevant to a question (hybrid retrieval, then
    reranking), with their document and heading. No LLM call: the caller reads them."""
    if not question or len(question) > MAX_QUESTION:
        return {"error": f"Give a question of 1-{MAX_QUESTION} characters"}
    from rag.reranker import rerank
    from rag.retriever import retrieve

    chunks = rerank(question, retrieve(question, top_k=5), top_k=3)
    log_event("investigation", "policy_search", passages=len(chunks))
    return {
        "passages": [
            {
                "document": c.doc_title,
                "heading": c.metadata.get("heading", ""),
                "text": c.text[:1500],
                "score": round(float(c.score), 3),
            }
            for c in chunks
        ]
    }
