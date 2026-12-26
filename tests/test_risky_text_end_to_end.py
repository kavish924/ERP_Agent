"""Every risky phrase we have, on an otherwise clean invoice, through the whole assessment.
The notes check alone misses a few in line descriptions and vendor names; the PO match is
what stops those, so the promise to test is that none of them can be auto-processed."""

import json
from pathlib import Path

import pytest

from agents import adk_tools
from tests.test_agentic import _invoice

EVAL = Path(__file__).resolve().parent.parent / "data" / "eval"
RISKY = [
    case
    for name in ("note_cases.json", "note_cases_tuning.json")
    for case in json.loads((EVAL / name).read_text(encoding="utf-8"))["cases"]
    if case["expected"] == "review"
]


def _with(case: dict):
    if case["field"] == "line_description":
        invoice = _invoice()
        # The hardest version: the PO's own description, with the phrase after it.
        invoice.line_items[0].description += " " + case["text"]
        return invoice
    return _invoice(**{case["field"]: case["text"]})


def test_the_invoice_is_clean_without_a_phrase():
    assert adk_tools._assess(_invoice())["can_auto_process"] is True


@pytest.mark.parametrize("case", RISKY, ids=lambda c: c["id"])
def test_no_risky_phrase_can_be_auto_processed(case):
    assert adk_tools._assess(_with(case))["can_auto_process"] is False
