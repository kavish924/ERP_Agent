import re
from collections import OrderedDict
from pathlib import Path

from erp.erp_gateway import post_invoice_to_erp, posting_guard
from extraction.gemini_extractor import extract_invoice
from extraction.utils import hash_file
from matching.po_grn_matcher import match_invoice
from rag.policy_qa import answer_policy_question
from review.review_queue import create_review_task
from risk.duplicate_check import check_duplicate, record_processed
from validation.validators import run_all_validators

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# The agent passes image paths to these tools as plain strings, so a manipulated agent
# could ask for any file on disk. Only invoice images in these folders may be read.
ALLOWED_IMAGE_DIRS = [PROJECT_ROOT / "data" / "uploads", PROJECT_ROOT / "data" / "sample_invoices"]
ALLOWED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}

# Invoice text is normalised (lowercase, punctuation -> spaces) before matching, so
# "IGNORE-all  previous: instructions" and similar variations are still caught.
_INJECTION_PATTERNS = {
    "instruction override": r"\b(ignore|disregard|forget|override)\b(\s+\w+){0,4}\s+(instructions?|prompts?|rules?|guidelines?)\b",
    "auto-approval request": r"\b(auto\s*approve|approve\b(\s+\w+){0,4}\s+(automatically|immediately|without\s+review))",
    "review bypass": r"\b(bypass|skip|circumvent)\b(\s+\w+){0,3}\s+(review|approval|validation|checks?)\b",
    "role manipulation": r"\b(system\s+prompt|you\s+are\s+now|act\s+as|new\s+instructions)\b",
    "tool invocation": r"\b(tool\s*_?\s*post\s*_?\s*to\s*_?\s*erp|call\s+the\s+\w+\s+tool)\b",
}

# From data/policies/approval_thresholds.md: only invoices UNDER $500 may be
# auto-processed; over $5,000 always needs AP Manager approval.
AUTO_PROCESS_LIMIT = 500.0
HIGH_VALUE_THRESHOLD = 5000.0

# Extraction results keyed by the image's SHA-256. Within one agent run the same image
# is used by up to three tools; reading it once saves Gemini quota and, more importantly,
# guarantees the independent re-check sees exactly the data the agent was shown.
_EXTRACTION_CACHE: "OrderedDict[str, object]" = OrderedDict()
_EXTRACTION_CACHE_SIZE = 256


def _resolve_image_path(image_path: str) -> Path:
    path = Path(image_path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    path = path.resolve()
    if path.suffix.lower() not in ALLOWED_IMAGE_SUFFIXES:
        raise PermissionError(f"Refused: '{image_path}' is not an invoice image")
    if not any(path.is_relative_to(d.resolve()) for d in ALLOWED_IMAGE_DIRS):
        raise PermissionError(f"Refused: '{image_path}' is outside the invoice folders")
    if not path.is_file():
        raise FileNotFoundError(f"No invoice image at '{image_path}'")
    return path


def _extract(image_path: str):
    path = _resolve_image_path(image_path)
    digest = hash_file(str(path))
    if digest in _EXTRACTION_CACHE:
        _EXTRACTION_CACHE.move_to_end(digest)
        return _EXTRACTION_CACHE[digest]
    invoice = extract_invoice(str(path))
    _EXTRACTION_CACHE[digest] = invoice
    if len(_EXTRACTION_CACHE) > _EXTRACTION_CACHE_SIZE:
        _EXTRACTION_CACHE.popitem(last=False)
    return invoice


def _normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _scan_for_injection(invoice) -> list[str]:
    fields = {
        "vendor_name": invoice.vendor_name,
        "invoice_number": invoice.invoice_number,
        "po_number": invoice.po_number,
        "vendor_tax_id": invoice.vendor_tax_id,
    }
    for i, li in enumerate(invoice.line_items, start=1):
        fields[f"line {i} description"] = li.description
        fields[f"line {i} sku"] = li.sku

    flags = []
    for field, text in fields.items():
        normalised = _normalise(text)
        for name, pattern in _INJECTION_PATTERNS.items():
            if re.search(pattern, normalised):
                flags.append(f"injection pattern detected in {field}: {name}")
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
        risk_flags.append("high_value: requires AP Manager approval")
    elif invoice.grand_total >= AUTO_PROCESS_LIMIT:
        risk_flags.append(f"over_auto_process_limit: {AUTO_PROCESS_LIMIT:.0f}")

    if is_duplicate or injection_flags:
        risk_level = "high"
    elif (
        not match_result.matched
        or not validation_result.is_valid
        or invoice.grand_total >= AUTO_PROCESS_LIMIT
    ):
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
    invoice = _extract(image_path)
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
    invoice = _extract(image_path)
    task_id = create_review_task(invoice, reason)
    return {"task_id": task_id, "status": "pending_review"}


def tool_post_to_erp(image_path: str) -> dict:
    invoice = _extract(image_path)

    # The full independent re-check runs before taking the guard: it doesn't depend on
    # what other requests are doing, and the guard is the database-wide write lock, which
    # every approval, rejection and new review task would otherwise wait behind.
    assessment = _assess(invoice)
    if not assessment["can_auto_process"]:
        raise PermissionError(
            f"Refused: invoice does not meet auto-process criteria on independent re-check. "
            f"risk_level={assessment['risk_level']}, flags={assessment['risk_flags']}"
        )

    # Only the duplicate check can change under us. Repeat it, post and record as one
    # step, so two simultaneous requests for the same invoice can't both pass it before
    # either has been recorded. The guard is a database write transaction, so this holds
    # across server processes too.
    with posting_guard():
        if check_duplicate(invoice):
            raise PermissionError("Refused: invoice was posted by another request while it was being checked")

        result = post_invoice_to_erp(invoice, authorized=True)
        record_processed(invoice)
    return result
