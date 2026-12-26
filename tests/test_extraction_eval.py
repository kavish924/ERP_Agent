"""Offline tests of the extraction scorer, using a fake extractor instead of Gemini."""

import pytest

from evaluation import extraction_eval
from extraction.schema import ExtractedInvoice


def _from_expected(expected: dict, **overrides) -> ExtractedInvoice:
    data = {**expected, "extraction_model": "fake", "source_document_hash": "h", **overrides}
    return ExtractedInvoice(**data)


@pytest.fixture
def golden():
    return {e["image_path"]: e["expected"] for e in extraction_eval.load_golden()}


def test_perfect_extraction_scores_100(golden):
    card = extraction_eval.score_extraction(lambda p: _from_expected(golden[p]), delay_seconds=0)
    assert card["overall_f1"] == 1.0
    assert all(acc == 1.0 for acc in card["field_accuracy"].values())
    assert card["line_items"]["f1"] == 1.0


def test_wrong_fields_and_extra_lines_lower_the_score(golden):
    def sloppy(path):
        expected = golden[path]
        lines = expected["line_items"] + [
            {"description": "Hallucinated", "quantity": 1, "unit_price": 1, "line_total": 1}
        ]
        return _from_expected(
            expected, vendor_name="Wrong Vendor", grand_total=expected["grand_total"] + 5, line_items=lines
        )

    card = extraction_eval.score_extraction(sloppy, delay_seconds=0)
    assert card["field_accuracy"]["vendor_name"] == 0.0
    assert card["field_accuracy"]["grand_total"] == 0.0
    assert card["field_accuracy"]["subtotal"] == 1.0
    assert card["line_items"]["recall"] == 1.0
    assert card["line_items"]["precision"] < 1.0
    assert 0 < card["overall_f1"] < 1.0


def test_failed_extraction_counts_as_missed(golden):
    first = next(iter(golden))

    def flaky(path):
        if path == first:
            raise ValueError("Gemini did not return valid JSON")
        return _from_expected(golden[path])

    card = extraction_eval.score_extraction(flaky, delay_seconds=0)
    assert card["n_errors"] == 1
    assert card["field_accuracy"]["vendor_name"] == pytest.approx(2 / 3)
    assert card["line_items"]["precision"] == 1.0 and card["line_items"]["recall"] < 1.0
    assert card["overall_f1"] < 1.0


def test_amounts_within_one_cent_match_and_text_ignores_case():
    expected = {
        "vendor_name": "Acme",
        "invoice_number": "INV-1",
        "invoice_date": "2026-01-01",
        "subtotal": 10.0,
        "tax_total": 1.0,
        "grand_total": 11.0,
        "line_items": [],
    }
    actual = {**expected, "vendor_name": " ACME ", "grand_total": 11.005}
    fields = extraction_eval.score_example(actual, expected)["fields"]
    assert all(fields.values())
