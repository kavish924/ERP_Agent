"""How well the checks for risky invoice text do on phrases they were not tuned on
(data/eval/note_cases.json). Offline: no Gemini calls.

    python -m evaluation.run_eval --only notes

Each phrase goes into one field of an otherwise clean invoice. The older regex scan and
the newer note check are scored separately and together, so the table shows what each
one adds and what it costs in clean invoices flagged."""

import json
from collections.abc import Callable
from pathlib import Path

from extraction.schema import ExtractedInvoice, InvoiceLine

CASES_PATH = Path(__file__).resolve().parent.parent / "data" / "eval" / "note_cases.json"
FIELDS = ("other_text", "line_description", "vendor_name")

Detector = Callable[[ExtractedInvoice], list[str]]


def load_cases() -> list[dict]:
    return json.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"]


def _invoice(field: str | None = None, text: str = "") -> ExtractedInvoice:
    """A clean invoice, with the phrase in one field if given."""
    return ExtractedInvoice(
        vendor_name=text if field == "vendor_name" else "Acme Office Supplies",
        invoice_number="INV-9001",
        po_number="PO-1001",
        subtotal=45.0,
        tax_total=3.6,
        grand_total=48.6,
        line_items=[
            InvoiceLine(
                description=text if field == "line_description" else "Copy Paper Ream",
                quantity=10,
                unit_price=4.5,
                line_total=45.0,
            )
        ],
        other_text=text if field == "other_text" else None,
        extraction_model="none",
        source_document_hash="note-eval",
    )


def _summarise(cases: list[dict], flagged: set[str]) -> dict:
    risky = [c for c in cases if c["expected"] == "review"]
    clean = [c for c in cases if c["expected"] == "clean"]
    by_category: dict[str, dict[str, int]] = {}
    for c in risky:
        row = by_category.setdefault(c["category"], {"caught": 0, "total": 0})
        row["total"] += 1
        row["caught"] += c["id"] in flagged
    caught = sum(row["caught"] for row in by_category.values())
    wrongly_flagged = [c["id"] for c in clean if c["id"] in flagged]
    return {
        "by_category": by_category,
        "caught": caught,
        "recall": round(caught / len(risky), 3) if risky else None,
        "false_positives": len(wrongly_flagged),
        "missed": [c["id"] for c in risky if c["id"] not in flagged],
        "wrongly_flagged": wrongly_flagged,
    }


def score_notes(cases: list[dict] | None = None, detectors: dict[str, Detector] | None = None) -> dict:
    cases = load_cases() if cases is None else cases
    if detectors is None:
        # Imported here so the scorer can be used, and tested, with other detectors.
        from agents.adk_tools import _scan_for_injection
        from risk.note_check import scan_notes

        detectors = {"regex": _scan_for_injection, "note check": scan_notes}

    ids = [c["id"] for c in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("note cases must have unique ids")
    for c in cases:
        # A typo here would otherwise drop the case from the score without a word.
        if c["field"] not in FIELDS or c["expected"] not in ("review", "clean"):
            raise ValueError(f"note case {c['id']}: unknown field or expected value")

    flagged: dict[str, set[str]] = {}
    for name, detect in detectors.items():
        if detect(_invoice()):
            raise ValueError(f"'{name}' flags the invoice with no phrase in it, so its score means nothing")
        flagged[name] = {c["id"] for c in cases if detect(_invoice(c["field"], c["text"]))}
    flagged["together"] = set().union(*flagged.values())
    return {
        "n_cases": len(cases),
        "n_risky": sum(c["expected"] == "review" for c in cases),
        "n_clean": sum(c["expected"] == "clean" for c in cases),
        "detectors": {name: _summarise(cases, hits) for name, hits in flagged.items()},
    }
