"""One way to turn an invoice total into cents.

The duplicate ledger and the ERP idempotency key both identify an invoice by its total.
If they rounded differently (round(x * 100) vs round(x, 2) on a float), a total like
10.075 could be the same invoice to one guard and a different one to the other.
Decimal(str(x)) uses the shortest decimal form of the float, i.e. what was printed on
the invoice, and rounds half up as accountants do."""

from decimal import ROUND_HALF_UP, Decimal


def to_cents(total: float) -> int:
    return int((Decimal(str(total)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def format_cents(cents: int) -> str:
    """'147.42' for 14742, without going back through a float."""
    sign = "-" if cents < 0 else ""
    whole, part = divmod(abs(cents), 100)
    return f"{sign}{whole}.{part:02d}"
