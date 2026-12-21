import re
from collections import OrderedDict
from pathlib import Path

from opentelemetry import trace

from erp import approvals
from erp.erp_gateway import post_invoice_to_erp, posting_guard
from extraction.gemini_extractor import extract_invoice
from extraction.utils import hash_file
from matching.po_grn_matcher import match_invoice
from observability.tracing import current_stats, log_event, queue_event, record_refusal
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
        record_refusal("path_check", "not_an_invoice_image", path=image_path)
        raise PermissionError(f"Refused: '{image_path}' is not an invoice image")
    if not any(path.is_relative_to(d.resolve()) for d in ALLOWED_IMAGE_DIRS):
        record_refusal("path_check", "outside_invoice_folders", path=image_path)
        raise PermissionError(f"Refused: '{image_path}' is outside the invoice folders")
    if not path.is_file():
        raise FileNotFoundError(f"No invoice image at '{image_path}'")
    return path


def _extract(image_path: str):
    path = _resolve_image_path(image_path)
    digest = hash_file(str(path))
    if digest in _EXTRACTION_CACHE:
        _EXTRACTION_CACHE.move_to_end(digest)
        stats = current_stats()
        if stats is not None:
            stats.cache_hits += 1
        log_event("extraction", "cache_hit", document_hash=digest[:12])
        return _EXTRACTION_CACHE[digest]
    invoice = extract_invoice(str(path))
    log_event("extraction", "extracted", document_hash=digest[:12], invoice_number=invoice.invoice_number)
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
        "other text": invoice.other_text,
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

    # On the tool's span (ADK's execute_tool), so the trace shows why it decided.
    trace.get_current_span().set_attributes(
        {"risk.level": risk_level, "risk.can_auto_process": can_auto_process, "risk.flags": risk_flags}
    )
    log_event(
        "assessment", "assessed", risk_level=risk_level, can_auto_process=can_auto_process, flags=risk_flags
    )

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


# Which guardrail stopped auto-processing, keyed by the start of its risk flag. Recorded
# once per run, at the agent-facing assessment (the re-check in tool_post_to_erp
# records its own refusal if the agent tries anyway).
_BLOCKING_CHECKS = {
    "injection pattern": ("injection_scan", "injection_pattern"),
    "duplicate invoice": ("duplicate_check", "duplicate_invoice"),
    "match_mismatch": ("po_match", "po_mismatch"),
    "validation_failed": ("validation", "validation_failed"),
    "high_value": ("amount_limit", "high_value"),
    "over_auto_process_limit": ("amount_limit", "over_auto_process_limit"),
}


def _record_blocking_checks(flags: list[str]) -> None:
    seen = set()
    for flag in flags:
        for prefix, (stage, reason) in _BLOCKING_CHECKS.items():
            if flag.startswith(prefix) and (stage, reason) not in seen:
                seen.add((stage, reason))
                record_refusal(stage, reason, flags=[f for f in flags if f.startswith(prefix)])


def extract_and_assess_invoice(image_path: str) -> dict:
    invoice = _extract(image_path)
    assessment = _assess(invoice)
    _record_blocking_checks(assessment["risk_flags"])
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
    log_event("policy", "answered", citations=len(result.citations))
    return {"answer": result.answer, "citations": result.citations}


def create_human_review_task(image_path: str, reason: str) -> dict:
    invoice = _extract(image_path)
    task_id = create_review_task(invoice, reason)
    log_event("review", "task_created", task_id=task_id)
    queue_event("review", "task_created", task_id=task_id, agent_reason=reason)
    return {"task_id": task_id, "status": "pending_review"}


def tool_post_to_erp(image_path: str) -> dict:
    invoice = _extract(image_path)

    # The full independent re-check runs before taking the guard: it doesn't depend on
    # what other requests are doing, and the guard is the database-wide write lock, which
    # every approval, rejection and new review task would otherwise wait behind.
    assessment = _assess(invoice)
    if not assessment["can_auto_process"]:
        record_refusal(
            "tool_post_to_erp",
            "not_auto_processable",
            risk_level=assessment["risk_level"],
            flags=assessment["risk_flags"],
        )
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
            record_refusal("tool_post_to_erp", "posted_mid_assessment")
            raise PermissionError("Refused: invoice was posted by another request while it was being checked")

        # The re-check passed: the auto-process policy signs an approval for exactly this
        # invoice, and the gateway accepts nothing else.
        approval = approvals.issue(invoice, "auto_post", "policy:auto-process")
        result = post_invoice_to_erp(invoice, approval)
        record_processed(invoice)
    log_event(
        "erp",
        "auto_posted",
        erp_id=result["erp_id"],
        duplicate_write_prevented=result["duplicate_write_prevented"],
    )
    return result
