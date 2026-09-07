_POSTED_INVOICES: dict[str, dict] = {} 


def post_invoice(idempotency_key: str, invoice_data: dict) -> dict:
    if idempotency_key in _POSTED_INVOICES:
        return {**_POSTED_INVOICES[idempotency_key], "duplicate_write_prevented": True}

    record = {"erp_id": f"MOCK-{len(_POSTED_INVOICES) + 1:06d}", **invoice_data}
    _POSTED_INVOICES[idempotency_key] = record
    return {**record, "duplicate_write_prevented": False}


def get_posted_count() -> int:
    return len(_POSTED_INVOICES)


def get_all_posted() -> dict[str, dict]:
    return dict(_POSTED_INVOICES)