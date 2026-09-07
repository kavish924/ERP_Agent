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


def validate_arithmetic(invoice: ExtractedInvoice, result: ValidationResult, tolerance: float = 0.01) -> None:
    """Line items must sum to subtotal; subtotal + tax must equal grand_total, within tolerance."""
    computed_subtotal = sum(line.line_total for line in invoice.line_items)
    if abs(computed_subtotal - invoice.subtotal) > tolerance:
        result.errors.append(
            f"line items sum ({computed_subtotal}) does not match subtotal ({invoice.subtotal})"
        )
    if abs((invoice.subtotal + invoice.tax_total) - invoice.grand_total) > tolerance:
        result.errors.append(
            f"subtotal + tax ({invoice.subtotal + invoice.tax_total}) does not match grand_total ({invoice.grand_total})"
        )


def validate_confidence(invoice: ExtractedInvoice, result: ValidationResult, min_confidence: float = 0.6) -> None:
    low_confidence_fields = [
        field for field, conf in invoice.field_confidences.items() if conf < min_confidence
    ]
    if low_confidence_fields:
        result.warnings.append(f"low confidence fields: {low_confidence_fields}")


def run_all_validators(invoice: ExtractedInvoice) -> ValidationResult:
    result = ValidationResult()
    validate_required_fields(invoice, result)
    validate_arithmetic(invoice, result)
    validate_confidence(invoice, result)
    return result
