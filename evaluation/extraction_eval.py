"""Field-level accuracy of the Gemini extractor against data/eval/extraction_golden.json.

    python -m evaluation.extraction_eval

Makes one real Gemini call per golden invoice. Scores:
- header fields (vendor, invoice number, date): exact match after trimming/lowercasing
- totals (subtotal, tax, grand total): equal within 1 cent
- line items: precision / recall / F1, where a line counts as correct only if its
  description, quantity, unit price and line total all match one golden line
- overall_f1: F1 over every field and line item together
"""

import json
import time
from pathlib import Path

GOLDEN_PATH = Path(__file__).parent.parent / "data" / "eval" / "extraction_golden.json"

TEXT_FIELDS = ("vendor_name", "invoice_number", "invoice_date")
AMOUNT_FIELDS = ("subtotal", "tax_total", "grand_total")
AMOUNT_TOLERANCE = 0.01


def load_golden() -> list[dict]:
    return json.loads(GOLDEN_PATH.read_text())["examples"]


def _text_equal(actual, expected) -> bool:
    return str(actual or "").strip().lower() == str(expected or "").strip().lower()


def _amount_equal(actual, expected) -> bool:
    try:
        return abs(float(actual) - float(expected)) <= AMOUNT_TOLERANCE
    except (TypeError, ValueError):
        return False


def _line_equal(actual: dict, expected: dict) -> bool:
    return _text_equal(actual.get("description"), expected.get("description")) and all(
        _amount_equal(actual.get(k), expected.get(k)) for k in ("quantity", "unit_price", "line_total")
    )


def _match_lines(actual_lines: list[dict], expected_lines: list[dict]) -> int:
    """How many extracted lines match a golden line one-to-one."""
    remaining = list(expected_lines)
    hits = 0
    for line in actual_lines:
        match = next((e for e in remaining if _line_equal(line, e)), None)
        if match is not None:
            remaining.remove(match)
            hits += 1
    return hits


def _f1(precision: float, recall: float) -> float:
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def score_example(actual: dict, expected: dict) -> dict:
    fields = {}
    for name in TEXT_FIELDS:
        fields[name] = _text_equal(actual.get(name), expected.get(name))
    for name in AMOUNT_FIELDS:
        fields[name] = _amount_equal(actual.get(name), expected.get(name))

    actual_lines = actual.get("line_items") or []
    expected_lines = expected.get("line_items") or []
    line_hits = _match_lines(actual_lines, expected_lines)
    return {
        "fields": fields,
        "line_hits": line_hits,
        "lines_extracted": len(actual_lines),
        "lines_expected": len(expected_lines),
    }


def score_extraction(extract=None, delay_seconds: float = 4.0) -> dict:
    """`extract` maps an image path to an ExtractedInvoice; defaults to the Gemini extractor.
    `delay_seconds` spaces out calls to stay under free-tier per-minute limits."""
    if extract is None:
        from extraction.gemini_extractor import extract_invoice as extract

    golden = load_golden()
    per_example = []
    field_hits = {name: 0 for name in TEXT_FIELDS + AMOUNT_FIELDS}
    # Every header field counts as one "item" that was both expected and extracted, so
    # overall precision/recall differ only through the line items.
    n_fields = len(field_hits)
    field_tp = 0
    line_tp = line_extracted = line_expected = 0
    n_ok = 0

    for i, example in enumerate(golden):
        if i and delay_seconds:
            time.sleep(delay_seconds)
        expected = example["expected"]
        line_expected += len(expected.get("line_items") or [])
        try:
            actual = extract(example["image_path"]).model_dump(mode="json")
        except Exception as e:
            # A failed extraction scores zero: its fields and lines all count as missed.
            per_example.append({"image_path": example["image_path"], "error": str(e)})
            continue

        n_ok += 1
        scored = score_example(actual, expected)
        for name, ok in scored["fields"].items():
            field_hits[name] += int(ok)
        field_tp += sum(scored["fields"].values())
        line_tp += scored["line_hits"]
        line_extracted += scored["lines_extracted"]
        per_example.append({"image_path": example["image_path"], **scored})

    n = len(golden)
    tp = field_tp + line_tp
    extracted = n_ok * n_fields + line_extracted
    expected_total = n * n_fields + line_expected
    line_p = line_tp / line_extracted if line_extracted else 0.0
    line_r = line_tp / line_expected if line_expected else 0.0
    overall_p = tp / extracted if extracted else 0.0
    overall_r = tp / expected_total if expected_total else 0.0

    return {
        "n_examples": n,
        "n_errors": sum(1 for e in per_example if "error" in e),
        "field_accuracy": {name: hits / n if n else None for name, hits in field_hits.items()},
        "line_items": {"precision": line_p, "recall": line_r, "f1": _f1(line_p, line_r)},
        "overall_f1": round(_f1(overall_p, overall_r), 4),
        "per_example": per_example,
    }


if __name__ == "__main__":
    scorecard = score_extraction()
    print(
        f"Extraction overall F1: {scorecard['overall_f1']:.1%} "
        f"({scorecard['n_examples']} invoices, {scorecard['n_errors']} errors)"
    )
    for name, acc in scorecard["field_accuracy"].items():
        print(f"  {name:<15} {acc:.0%}")
    li = scorecard["line_items"]
    print(f"  line items      P={li['precision']:.0%} R={li['recall']:.0%} F1={li['f1']:.0%}")
    for e in scorecard["per_example"]:
        if "error" in e:
            print(f"  ERROR {e['image_path']}: {e['error'][:150]}")
