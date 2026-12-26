from extraction.schema import ExtractedInvoice


class ValidationResult:
    def __init__(self):
        self.errors: list[str] = []
        self.warnings: list[str] = []

    @property
    def is_valid(self) -> bool:
        return len(self.errors) == 0


def validate_required_fields(invoice: ExtractedInvoice, result: ValidationResult) -> None:
    if not invoice.vendor_name:
        result.errors.append("missing vendor_name")
    if not invoice.invoice_number:
        result.errors.append("missing invoice_number")


def validate_amounts(invoice: ExtractedInvoice, result: ValidationResult) -> None:
    """Totals must be present and non-negative. A missing total is extracted as 0."""
    if invoice.grand_total <= 0:
        result.errors.append(f"grand_total must be positive (got {invoice.grand_total})")
    if invoice.subtotal < 0:
        result.errors.append(f"subtotal is negative ({invoice.subtotal})")
    if invoice.tax_total < 0:
        result.errors.append(f"tax_total is negative ({invoice.tax_total})")
    if not invoice.line_items:
        result.errors.append("no line items on invoice")
    for line in invoice.line_items:
        if line.quantity <= 0 or line.unit_price < 0 or line.line_total < 0:
            result.errors.append(
                f"line '{line.description}' has an invalid quantity/price/total "
                f"({line.quantity} x {line.unit_price} = {line.line_total})"
            )


def validate_arithmetic(invoice: ExtractedInvoice, result: ValidationResult, tolerance: float = 0.01) -> None:
    """Each line's qty x unit price must equal its line total; line items must sum to the
    printed subtotal; subtotal + tax must equal the printed grand_total, within tolerance."""
    for line in invoice.line_items:
        expected = round(line.quantity * line.unit_price, 2)
        if abs(expected - line.line_total) > tolerance:
            result.errors.append(
                f"line '{line.description}': {line.quantity} x {line.unit_price} = {expected}, "
                f"but line total is {line.line_total}"
            )

    computed_subtotal = round(sum(line.line_total for line in invoice.line_items), 2)
    if abs(computed_subtotal - invoice.subtotal) > tolerance:
        result.errors.append(
            f"line items sum ({computed_subtotal}) does not match subtotal ({invoice.subtotal})"
        )
    if abs((invoice.subtotal + invoice.tax_total) - invoice.grand_total) > tolerance:
        result.errors.append(
            f"subtotal + tax ({invoice.subtotal + invoice.tax_total}) does not match grand_total ({invoice.grand_total})"
        )


def validate_confidence(
    invoice: ExtractedInvoice, result: ValidationResult, min_confidence: float = 0.6
) -> None:
    low_confidence_fields = [
        field for field, conf in invoice.field_confidences.items() if conf < min_confidence
    ]
    if low_confidence_fields:
        result.warnings.append(f"low confidence fields: {low_confidence_fields}")


def run_all_validators(invoice: ExtractedInvoice) -> ValidationResult:
    result = ValidationResult()
    validate_required_fields(invoice, result)
    validate_amounts(invoice, result)
    validate_arithmetic(invoice, result)
    validate_confidence(invoice, result)
    return result
