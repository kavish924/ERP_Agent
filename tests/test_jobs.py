"""Background invoice jobs and their server-sent event stream. The agent is faked."""

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient

import api_server
import jobs as jobs_module

STEPS = [
    {"type": "tool_call", "name": "extract_and_assess_invoice", "args": {"image_path": "x"}},
    {"type": "tool_result", "name": "extract_and_assess_invoice", "result": {"risk_level": "low"}},
    {"type": "tool_call", "name": "tool_post_to_erp", "args": {"image_path": "x"}},
    {"type": "tool_result", "name": "tool_post_to_erp", "result": {"erp_id": "MOCK-000001"}},
]


@pytest.fixture
def registry(monkeypatch):
    fresh = jobs_module.JobRegistry(max_concurrent=2)
    monkeypatch.setattr(api_server, "jobs", fresh)
    return fresh


@pytest.fixture
def client(tmp_path, monkeypatch, registry):
    monkeypatch.setattr(api_server, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setenv("WARM_MODELS", "0")
    with TestClient(api_server.app) as c:  # one event loop for the whole test
        yield c


def fake_agent(steps=STEPS, delay=0.01, fail: BaseException | None = None):
    async def run(prompt, on_step=None):
        for step in steps:
            await asyncio.sleep(delay)
            if on_step:
                await on_step(step)
        if fail:
            raise fail
        return {"summary": "Posted as MOCK-000001", "trace": list(steps)}

    return run


def _start(client) -> str:
    res = client.post("/api/jobs", files={"file": ("inv.png", b"img", "image/png")})
    assert res.status_code == 202
    return res.json()["job_id"]


def _events(client, job_id) -> list[tuple[str, object]]:
    events, name = [], None
    with client.stream("GET", f"/api/jobs/{job_id}/events") as res:
        assert res.headers["content-type"].startswith("text/event-stream")
        for line in res.iter_lines():
            if line.startswith("event: "):
                name = line[len("event: ") :]
            elif line.startswith("data: "):
                events.append((name, json.loads(line[len("data: ") :])))
    return events


def _wait_until_finished(client, job_id, timeout=5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/api/jobs/{job_id}").json()
        if body["status"] in ("done", "error"):
            return body
        time.sleep(0.02)
    raise AssertionError("job didn't finish")


def test_a_job_answers_at_once_and_finishes_in_the_background(client, monkeypatch):
    monkeypatch.setattr(api_server, "_run_agent", fake_agent(delay=0.05))
    job_id = _start(client)
    assert client.get(f"/api/jobs/{job_id}").json()["status"] in ("queued", "running")

    body = _wait_until_finished(client, job_id)
    assert body["status"] == "done"
    assert body["steps"] == STEPS
    assert body["result"]["summary"] == "Posted as MOCK-000001"


def test_the_stream_sends_each_step_then_the_result(client, monkeypatch):
    monkeypatch.setattr(api_server, "_run_agent", fake_agent())
    events = _events(client, _start(client))

    assert [name for name, _ in events] == ["step"] * len(STEPS) + ["done"]
    assert [data for name, data in events if name == "step"] == STEPS
    assert events[-1][1]["trace"] == STEPS


def test_a_stream_opened_after_the_job_finished_replays_everything(client, monkeypatch):
    monkeypatch.setattr(api_server, "_run_agent", fake_agent())
    job_id = _start(client)
    _wait_until_finished(client, job_id)

    events = _events(client, job_id)
    assert [name for name, _ in events] == ["step"] * len(STEPS) + ["done"]


def test_a_rate_limit_inside_a_job_is_a_readable_429_event(client, monkeypatch):
    quota = RuntimeError("429 RESOURCE_EXHAUSTED. You exceeded your current quota")
    monkeypatch.setattr(api_server, "_run_agent", fake_agent(steps=STEPS[:1], fail=quota))
    events = _events(client, _start(client))

    assert events[-1] == ("error", {"status": 429, "detail": api_server.RATE_LIMIT_DETAIL})


def test_other_job_failures_do_not_leak_internals(client, monkeypatch):
    secret = ValueError("db password is hunter2")
    monkeypatch.setattr(api_server, "_run_agent", fake_agent(steps=[], fail=secret))
    name, error = _events(client, _start(client))[-1]

    assert name == "error" and error["status"] == 500
    assert "hunter2" not in error["detail"]


def test_unknown_jobs_are_404(client):
    assert client.get("/api/jobs/nope").status_code == 404
    assert client.get("/api/jobs/nope/events").status_code == 404


def test_jobs_reject_non_image_uploads(client):
    res = client.post("/api/jobs", files={"file": ("payload.py", b"x", "text/plain")})
    assert res.status_code == 400


def test_no_more_than_the_limit_run_at_once(client, monkeypatch, registry):
    running, peak = 0, 0

    async def slow(prompt, on_step=None):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.1)
        running -= 1
        return {"summary": "", "trace": []}

    monkeypatch.setattr(api_server, "_run_agent", slow)
    ids = [_start(client) for _ in range(5)]
    for job_id in ids:
        assert _wait_until_finished(client, job_id)["status"] == "done"
    assert peak == registry.max_concurrent


def test_finished_jobs_expire(client, monkeypatch, registry):
    monkeypatch.setattr(api_server, "_run_agent", fake_agent(steps=[]))
    job_id = _start(client)
    _wait_until_finished(client, job_id)

    registry.jobs[job_id].finished_at = time.monotonic() - registry.ttl_seconds - 1
    assert client.get(f"/api/jobs/{job_id}").status_code == 404


def test_run_agent_reports_each_step_as_it_happens(monkeypatch):
    """The real _run_agent, with ADK's runner faked: steps reach on_step in order."""
    from types import SimpleNamespace as NS

    def part(**kw):
        return NS(text=kw.get("text"), function_call=kw.get("call"), function_response=kw.get("response"))

    events = [
        NS(content=NS(parts=[part(call=NS(name="extract_and_assess_invoice", args={"image_path": "x"}))])),
        NS(content=NS(parts=[part(response=NS(name="extract_and_assess_invoice", response={"ok": True}))])),
        NS(content=NS(parts=[part(text="All done")])),
    ]

    async def run_async(**kwargs):
        assert kwargs["run_config"] is api_server.RUN_CONFIG
        for e in events:
            yield e

    monkeypatch.setattr(api_server.runner, "run_async", run_async)
    seen = []

    async def on_step(step):
        seen.append(step)

    result = asyncio.run(api_server._run_agent("Process", on_step, mode="agent"))
    assert seen == result["trace"]
    assert [s["type"] for s in seen] == ["tool_call", "tool_result"]
    assert result["summary"] == "All done"
