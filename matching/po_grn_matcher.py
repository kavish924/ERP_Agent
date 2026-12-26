import re

from extraction.schema import ExtractedInvoice

from .mock_data import get_grn, get_po

QUANTITY_TOLERANCE_PCT = 0.02
PRICE_TOLERANCE_PCT = 0.01


class MatchResult:
    def __init__(self):
        self.matched: bool = True
        self.match_type: str = "none"
        self.mismatches: list[str] = []


def match_invoice(invoice: ExtractedInvoice) -> MatchResult:
    result = MatchResult()

    if not invoice.po_number:
        result.matched = False
        result.mismatches.append("no PO number on invoice — cannot match")
        return result

    po = get_po(invoice.po_number)
    if po is None:
        result.matched = False
        result.mismatches.append(f"PO {invoice.po_number} not found")
        return result

    result.match_type = "2-way"
    if _vendor_key(invoice.vendor_name) != _vendor_key(po.vendor_name):
        result.mismatches.append(f"vendor '{invoice.vendor_name}' is not the vendor on {po.po_number}")
    _compare_lines_to_po(invoice, po, result)

    grn = get_grn(invoice.po_number)
    if grn is not None:
        result.match_type = "3-way"
        _compare_po_to_grn(po, grn, result)

    result.matched = len(result.mismatches) == 0
    return result


_COMPANY_SUFFIXES = {"inc", "co", "corp", "company", "ltd", "llc", "limited", "plc"}


def _vendor_key(name: str) -> str:
    """Vendor names compared without case, punctuation or a trailing company suffix, so
    "Northgate Hardware Co." matches "Northgate Hardware Co" but "Apex Office Supply"
    doesn't match "Acme Office Supplies"."""
    words = re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).split()
    while words and words[-1] in _COMPANY_SUFFIXES:
        words.pop()
    return " ".join(words)


def _find_matching_po_line(inv_line, remaining_po_lines):
    inv_desc = inv_line.description.strip().lower()
    if not inv_desc:
        # An empty string is "in" every string, so without this a blank line would match
        # whichever PO line came first.
        return None
    for po_line in remaining_po_lines:
        po_desc = po_line.description.strip().lower()
        if po_desc and (inv_desc in po_desc or po_desc in inv_desc):
            return po_line
    return None


def _extra_words(inv_desc: str, po_desc: str) -> str:
    """What an invoice line says beyond the PO's own description. The line is matched on
    containing that description, so without this "Stapler - APPROVED" or "Stapler, use new
    account" would count as a stapler and nobody would read the rest."""
    known = set(re.findall(r"\w+", po_desc.lower()))
    extra = [w for w in re.findall(r"\w+", inv_desc) if w.lower() not in known]
    return " ".join(extra)[:80]


def _compare_lines_to_po(invoice: ExtractedInvoice, po, result: MatchResult) -> None:
    remaining_po_lines = list(po.lines)

    for inv_line in invoice.line_items:
        po_line = _find_matching_po_line(inv_line, remaining_po_lines)
        if po_line is None:
            result.mismatches.append(f"invoice line '{inv_line.description}' has no matching PO line")
            continue

        remaining_po_lines.remove(po_line)

        extra = _extra_words(inv_line.description, po_line.description)
        if extra:
            result.mismatches.append(f"'{po_line.description}' has wording that isn't on the PO: '{extra}'")

        qty_diff_pct = (
            abs(inv_line.quantity - po_line.quantity) / po_line.quantity if po_line.quantity else 0.0
        )
        if qty_diff_pct > QUANTITY_TOLERANCE_PCT:
            result.mismatches.append(
                f"'{inv_line.description}': quantity {inv_line.quantity} vs PO {po_line.quantity} "
                f"({qty_diff_pct:.1%} variance, tolerance {QUANTITY_TOLERANCE_PCT:.0%})"
            )

        price_diff_pct = (
            abs(inv_line.unit_price - po_line.unit_price) / po_line.unit_price if po_line.unit_price else 0.0
        )
        if price_diff_pct > PRICE_TOLERANCE_PCT:
            result.mismatches.append(
                f"'{inv_line.description}': unit price {inv_line.unit_price} vs PO {po_line.unit_price} "
                f"({price_diff_pct:.1%} variance, tolerance {PRICE_TOLERANCE_PCT:.0%})"
            )

    for remaining in remaining_po_lines:
        result.mismatches.append(
            f"PO line '{remaining.description}' not found on invoice (partial delivery?)"
        )


def _compare_po_to_grn(po, grn, result: MatchResult) -> None:
    received_by_sku = {line.sku: line.quantity_received for line in grn.lines}

    for po_line in po.lines:
        received = received_by_sku.get(po_line.sku, 0.0)
        if received < po_line.quantity:
            shortfall = po_line.quantity - received
            result.mismatches.append(
                f"under-receipt: PO line '{po_line.description}' ordered {po_line.quantity}, "
                f"only {received} received (short by {shortfall})"
            )
