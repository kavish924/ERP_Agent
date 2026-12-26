"""Rate limits on the endpoints that spend Gemini quota, and the upload size cap."""

import pytest
from fastapi.testclient import TestClient

import api_server
from rate_limit import WINDOW_SECONDS, SlidingWindowLimiter, client_ip

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 100


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("WARM_MODELS", "0")

    async def fake_run(prompt, on_step=None):
        return {"summary": "ok", "trace": []}

    monkeypatch.setattr(api_server, "_run_agent", fake_run)
    with TestClient(api_server.app) as c:
        yield c


def _upload(client, data=PNG, headers=None):
    return client.post("/api/jobs", files={"file": ("inv.png", data, "image/png")}, headers=headers or {})


def test_window_allows_the_limit_then_says_how_long_to_wait():
    limiter = SlidingWindowLimiter()
    assert all(limiter.check("a", 3, now=100.0 + i) == 0 for i in range(3))
    assert limiter.check("a", 3, now=103.0) == pytest.approx(WINDOW_SECONDS - 3)
    assert limiter.check("b", 3, now=103.0) == 0  # other clients unaffected
    assert limiter.check("a", 3, now=100.0 + WINDOW_SECONDS + 0.1) == 0  # oldest slot freed


def test_zero_turns_a_limit_off():
    limiter = SlidingWindowLimiter()
    assert all(limiter.check("a", 0) == 0 for _ in range(1000))


def test_a_client_over_its_limit_gets_429_with_retry_after(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "2")
    assert [_upload(client).status_code for _ in range(2)] == [202, 202]
    blocked = _upload(client)
    assert blocked.status_code == 429
    assert 1 <= int(blocked.headers["Retry-After"]) <= 60


def test_the_limit_is_shared_by_policy_questions_and_invoices(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1")
    monkeypatch.setattr(api_server, "answer_policy_question", lambda q: None)
    assert _upload(client).status_code == 202
    assert client.post("/api/ask-policy", json={"question": "What is the limit?"}).status_code == 429


def test_the_global_limit_covers_all_clients(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "0")
    monkeypatch.setenv("RATE_LIMIT_GLOBAL_PER_MINUTE", "2")
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    codes = [_upload(client, headers={"X-Forwarded-For": f"10.0.0.{i}"}).status_code for i in range(3)]
    assert codes == [202, 202, 429]


def test_reads_and_reviews_are_not_rate_limited(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1")
    assert all(client.get("/api/health").status_code == 200 for _ in range(5))
    assert all(client.get("/api/metrics").status_code == 200 for _ in range(5))


class _Req:
    def __init__(self, xff=None, peer="1.2.3.4"):
        self.headers = {"x-forwarded-for": xff} if xff else {}
        self.client = type("C", (), {"host": peer})()


def test_forwarded_for_is_ignored_unless_a_proxy_is_trusted(monkeypatch):
    monkeypatch.delenv("TRUSTED_PROXY_HOPS", raising=False)
    assert client_ip(_Req(xff="6.6.6.6")) == "1.2.3.4"


def test_only_the_entry_added_by_the_trusted_proxy_counts(monkeypatch):
    """A client can prepend anything; the trusted proxy's entry is last."""
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "1")
    assert client_ip(_Req(xff="6.6.6.6, 9.9.9.9")) == "9.9.9.9"
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "2")
    assert client_ip(_Req(xff="6.6.6.6, 9.9.9.9, 10.0.0.1")) == "9.9.9.9"
    assert client_ip(_Req(xff="9.9.9.9")) == "1.2.3.4"  # fewer entries than hops: use the peer


def test_an_upload_over_the_cap_is_refused_and_not_kept(client, monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_MB", "0.001")  # about 1 KB
    before = set(api_server.UPLOAD_DIR.iterdir())
    response = _upload(client, data=PNG + b"0" * 5000)
    assert response.status_code == 413
    assert "too large" in response.json()["detail"]
    assert set(api_server.UPLOAD_DIR.iterdir()) == before


def test_an_upload_over_the_cap_without_content_length_is_still_refused(monkeypatch):
    """A chunked body has no Content-Length; the cap applies while it's saved."""
    import io

    from starlette.datastructures import Headers, UploadFile

    monkeypatch.setenv("MAX_UPLOAD_MB", "0.001")
    before = set(api_server.UPLOAD_DIR.iterdir())
    big = UploadFile(io.BytesIO(b"0" * 5000), filename="inv.png", headers=Headers({}))
    with pytest.raises(api_server.HTTPException) as exc:
        api_server._save_upload(big)
    assert exc.value.status_code == 413
    assert set(api_server.UPLOAD_DIR.iterdir()) == before


def test_an_empty_upload_is_refused(client):
    assert _upload(client, data=b"").status_code == 400


def test_policy_questions_have_a_length_limit(client, monkeypatch):
    monkeypatch.setattr(api_server, "answer_policy_question", lambda q: None)
    assert client.post("/api/ask-policy", json={"question": "x" * 1001}).status_code == 422
