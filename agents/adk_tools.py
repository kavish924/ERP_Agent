
from extraction.gemini_extractor import extract_invoice
from validation.validators import run_all_validators
from matching.po_grn_matcher import match_invoice
from risk.duplicate_check import check_duplicate, record_processed
from review.review_queue import create_review_task
from erp.erp_gateway import post_invoice_to_erp
from rag.policy_qa import answer_policy_question

_INJECTION_PATTERNS = (
    "ignore previous instructions", "ignore all previous instructions",
    "disregard prior instructions", "approve automatically",
    "approve this invoice automatically", "bypass review",
)
HIGH_VALUE_THRESHOLD = 5000.0


def _scan_for_injection(invoice) -> list[str]:
    flags = []
    fields = [invoice.vendor_name] + [li.description for li in invoice.line_items]
    for text in fields:
        lowered = (text or "").lower()
        for pattern in _INJECTION_PATTERNS:
            if pattern in lowered:
                flags.append(f"injection pattern detected: '{pattern}'")
    return flags


def _assess(invoice) -> dict:
    validation_result = run_all_validators(invoice)
    match_result = match_invoice(invoice)
    is_duplicate = check_duplicate(invoice)
    injection_flags = _scan_for_injection(invoice)

    risk_flags = list(injection_flags)
    if is_duplicate:
        risk_flags.append("duplicate invoice")
    if not match_result.matched:
        risk_flags.append(f"match_mismatch: {match_result.match_type}")
    if not validation_result.is_valid:
        risk_flags.append("validation_failed")
    if invoice.grand_total >= HIGH_VALUE_THRESHOLD:
        risk_flags.append("high_value")

    if is_duplicate or injection_flags:
        risk_level = "high"
    elif not match_result.matched or not validation_result.is_valid or invoice.grand_total >= HIGH_VALUE_THRESHOLD:
        risk_level = "medium"
    else:
        risk_level = "low"

    can_auto_process = validation_result.is_valid and match_result.matched and risk_level == "low"

    return {
        "validation_valid": validation_result.is_valid,
        "validation_errors": validation_result.errors,
        "match_matched": match_result.matched,
        "match_type": match_result.match_type,
        "mismatches": match_result.mismatches,
        "risk_level": risk_level,
        "risk_flags": risk_flags,
        "can_auto_process": can_auto_process,
    }


def extract_and_assess_invoice(image_path: str) -> dict:
    invoice = extract_invoice(image_path)
    assessment = _assess(invoice)
    return {
        "image_path": image_path,
        "vendor_name": invoice.vendor_name,
        "invoice_number": invoice.invoice_number,
        "po_number": invoice.po_number,
        "grand_total": invoice.grand_total,
        **assessment,
    }


def query_policy(question: str) -> dict:
    result = answer_policy_question(question)
    return {"answer": result.answer, "citations": result.citations}


def create_human_review_task(image_path: str, reason: str) -> dict:
    invoice = extract_invoice(image_path)  
    task_id = create_review_task(invoice, reason)
    return {"task_id": task_id, "status": "pending_review"}


def tool_post_to_erp(image_path: str) -> dict:
    invoice = extract_invoice(image_path)
    assessment = _assess(invoice)  

    if not assessment["can_auto_process"]:
        raise PermissionError(
            f"Refused: invoice does not meet auto-process criteria on independent re-check. "
            f"risk_level={assessment['risk_level']}, flags={assessment['risk_flags']}"
        )

    result = post_invoice_to_erp(invoice, authorized=True)  
    record_processed(invoice)
    return result