"""Offline API tests: upload handling and the authenticated review flow.
The agent itself is faked, so no Gemini calls are made."""

import pytest
from fastapi.testclient import TestClient
from google.genai import errors as genai_errors

import api_server
from agents import adk_agent
from extraction.schema import ExtractedInvoice, InvoiceLine
from review import review_queue
from risk import duplicate_check
from settings import gemini_retry_options

KEY = "test-key-123"


@pytest.fixture
def client(tmp_path, monkeypatch):
    # conftest.py already points the data files at tmp_path and creates tmp_path/uploads
    monkeypatch.setattr(api_server, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setenv("REVIEWER_KEYS", f"alice:{KEY}")

    async def fake_agent(prompt):
        return {"summary": prompt, "trace": []}

    monkeypatch.setattr(api_server, "_run_agent", fake_agent)
    return TestClient(api_server.app)


def _invoice(number="INV-API-1"):
    return ExtractedInvoice(
        vendor_name="Acme",
        invoice_number=number,
        subtotal=100.0,
        tax_total=10.0,
        grand_total=110.0,
        line_items=[InvoiceLine(description="Widget", quantity=10, unit_price=10.0, line_total=100.0)],
        extraction_model="test",
        source_document_hash="h",
    )


# --- 1. uploads -------------------------------------------------------------


def test_path_traversal_filename_stays_inside_upload_dir(client, tmp_path):
    res = client.post("/api/process-invoice", files={"file": ("../../agents/evil.png", b"img", "image/png")})
    assert res.status_code == 200
    saved = list((tmp_path / "uploads").iterdir())
    assert len(saved) == 1 and saved[0].suffix == ".png"
    assert "evil" not in saved[0].name and ".." not in res.json()["summary"]
    assert not (tmp_path / "agents").exists()


def test_same_filename_twice_does_not_overwrite(client, tmp_path):
    for _ in range(2):
        client.post("/api/process-invoice", files={"file": ("inv.png", b"img", "image/png")})
    assert len(list((tmp_path / "uploads").iterdir())) == 2


def test_non_image_upload_is_rejected(client):
    res = client.post("/api/process-invoice", files={"file": ("payload.py", b"x", "text/plain")})
    assert res.status_code == 400


def test_gemini_rate_limit_is_a_readable_429(client, monkeypatch):
    async def quota_exhausted(prompt):
        raise RuntimeError("429 RESOURCE_EXHAUSTED. You exceeded your current quota")

    monkeypatch.setattr(api_server, "_run_agent", quota_exhausted)

    res = client.post("/api/process-invoice", files={"file": ("inv.png", b"x", "image/png")})
    assert res.status_code == 429
    assert res.json()["detail"] == api_server.RATE_LIMIT_DETAIL


def test_other_agent_errors_still_surface(client, monkeypatch):
    async def broken(prompt):
        raise ValueError("something else")

    monkeypatch.setattr(api_server, "_run_agent", broken)

    with pytest.raises(ValueError):
        client.post("/api/process-invoice", files={"file": ("inv.png", b"x", "image/png")})


def test_rate_limit_is_found_by_status_code_anywhere_in_the_chain():
    class ClientError(Exception):
        code = 429

    try:
        try:
            raise ClientError("Quota exceeded")
        except ClientError as inner:
            raise RuntimeError("Tool call failed") from inner
    except RuntimeError as wrapped:
        assert api_server._is_rate_limit(wrapped)


@pytest.mark.parametrize(
    "message",
    ["grand_total mismatch: expected 429.00", "error in validators.py, line 429", "INV- 429 not found"],
)
def test_errors_that_merely_mention_429_are_not_rate_limits(message):
    assert not api_server._is_rate_limit(ValueError(message))


def test_agent_tools_run_off_the_event_loop():
    """Sync tools (extraction, SQLite waits) must not block other requests."""
    assert api_server.RUN_CONFIG.tool_thread_pool_config is not None


# --- 5. reviewer auth -------------------------------------------------------


def test_review_queue_requires_key(client):
    assert client.get("/api/review-queue").status_code == 401
    assert client.get("/api/review-queue", headers={"X-Reviewer-Key": "wrong"}).status_code == 401
    assert client.get("/api/review-queue", headers={"X-Reviewer-Key": KEY}).status_code == 200


def test_review_fails_closed_without_configured_keys(client, monkeypatch):
    monkeypatch.setenv("REVIEWER_KEYS", "")
    res = client.get("/api/review-queue", headers={"X-Reviewer-Key": KEY})
    assert res.status_code == 503


def test_approve_and_reject_require_key(client):
    task_id = review_queue.create_review_task(_invoice(), "mismatch")
    for action in ("approve", "reject"):
        res = client.post(f"/api/review-queue/{action}", json={"task_id": task_id})
        assert res.status_code == 401
    assert review_queue.get_pending_tasks()[0]["task_id"] == task_id


# --- 4. approval posts to ERP ----------------------------------------------


def test_approve_posts_to_erp_records_invoice_and_reviewer(client):
    invoice = _invoice()
    task_id = review_queue.create_review_task(invoice, "mismatch")
    assert "invoice" not in review_queue.get_pending_tasks()[0]

    res = client.post("/api/review-queue/approve", json={"task_id": task_id}, headers={"X-Reviewer-Key": KEY})
    assert res.status_code == 200
    assert res.json()["erp_id"].startswith("MOCK-")

    task = review_queue.get_all_tasks()[0]
    assert task["status"] == "approved" and task["reviewed_by"] == "alice" and task["erp_id"]
    assert duplicate_check.check_duplicate(invoice)


def test_task_cannot_be_decided_twice(client):
    task_id = review_queue.create_review_task(_invoice("INV-API-2"), "mismatch")
    h = {"X-Reviewer-Key": KEY}
    assert client.post("/api/review-queue/reject", json={"task_id": task_id}, headers=h).status_code == 200
    assert client.post("/api/review-queue/approve", json={"task_id": task_id}, headers=h).status_code == 409


def test_unknown_task_is_404(client):
    res = client.post(
        "/api/review-queue/approve", json={"task_id": "REVIEW-nope"}, headers={"X-Reviewer-Key": KEY}
    )
    assert res.status_code == 404


# --- CORS -------------------------------------------------------------------


def test_allowed_origins_come_from_env(monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://app.example.com/, http://localhost:3000")
    assert api_server._allowed_origins() == ["https://app.example.com", "http://localhost:3000"]
    monkeypatch.delenv("ALLOWED_ORIGINS")
    assert api_server._allowed_origins() == ["http://localhost:3000"]


def test_cors_allows_the_reviewer_key_header(client):
    res = client.options(
        "/api/review-queue",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-reviewer-key",
        },
    )
    assert res.status_code == 200
    assert res.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_a_busy_gemini_is_reported_as_busy_not_as_our_error():
    busy = RuntimeError("tool failed")
    busy.__cause__ = genai_errors.ServerError(
        503, {"error": {"message": "high demand", "status": "UNAVAILABLE"}}
    )
    assert api_server._gemini_unavailable(busy) == (503, api_server.BUSY_DETAIL)
    assert api_server._job_error(busy) == {"status": 503, "detail": api_server.BUSY_DETAIL}
    assert api_server._gemini_unavailable(ValueError("line 503 is wrong")) is None


def test_every_gemini_client_retries_overloads_but_not_the_quota():
    options = adk_agent.root_agent.model.retry_options
    assert options == gemini_retry_options()
    assert options.attempts > 1 and 503 in options.http_status_codes
    assert 429 not in options.http_status_codes
