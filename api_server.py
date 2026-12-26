import asyncio
import json
import logging
import os
import re
import secrets
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from google.adk.agents.run_config import RunConfig, ToolThreadPoolConfig
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field

load_dotenv()

from observability.tracing import setup_tracing

# Before the agent is built, so ADK's spans go to our provider from the first run.
setup_tracing()

from agents import pipeline
from agents.adk_agent import root_agent
from agents.adk_tools import create_human_review_task
from jobs import JobRegistry
from observability import decisions
from observability.tracing import add_usage, async_run_span, log_event, run_span
from rag.policy_qa import answer_policy_question
from rate_limit import limit_gemini_calls
from review.review_queue import ReviewError, approve_task, get_pending_tasks, reject_task
from settings import agent_mode, gemini_model_id

log = logging.getLogger("uvicorn.error")


def _warm_models() -> None:
    """Load everything a policy question needs before the first request arrives: the
    embedding model, the reranker, the Chroma collection and the in-memory BM25 index.
    Lazily, the first question after every restart paid several seconds for this."""
    from rag.reranker import _get_reranker
    from rag.retriever import _ensure_bm25_index, _get_collection, _get_embedder

    started = time.perf_counter()
    _get_embedder()
    _get_reranker()
    _get_collection()
    _ensure_bm25_index()
    log.info("Policy search models loaded in %.1fs", time.perf_counter() - started)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # WARM_MODELS=0 skips this, e.g. for quick local restarts while working on other code.
    if os.environ.get("WARM_MODELS", "1") != "0":
        try:
            # In a worker thread so the event loop isn't blocked while weights load.
            await asyncio.to_thread(_warm_models)
        except Exception:
            # Don't refuse to start: everything still loads lazily on first use.
            log.exception("Couldn't preload the policy search models; they'll load on first use")
    yield


app = FastAPI(title="Invoice-to-ERP Agent API", lifespan=lifespan)


def _allowed_origins() -> list[str]:
    """ALLOWED_ORIGINS in .env: comma-separated frontend URLs, e.g. your Vercel domain.
    Defaults to the local dev server."""
    raw = os.environ.get("ALLOWED_ORIGINS", "http://localhost:3000")
    return [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]


def max_upload_bytes() -> int:
    """MAX_UPLOAD_MB in .env, default 10. Invoice images are far smaller."""
    return int(float(os.environ.get("MAX_UPLOAD_MB", "10")) * 1024 * 1024)


UPLOAD_TOO_LARGE = "The file is too large. Upload an invoice image under {mb:g} MB."
UPLOAD_PATHS = {"/api/process-invoice", "/api/jobs"}


@app.middleware("http")
async def reject_large_uploads(request: Request, call_next):
    """Refuse an oversized upload from its Content-Length before the body is read. A
    body sent without one (chunked) is capped while it's saved, in _save_upload."""
    if request.method == "POST" and request.url.path in UPLOAD_PATHS:
        length = request.headers.get("content-length")
        limit = max_upload_bytes()
        # Allow a little for the multipart envelope around the file itself.
        if length and length.isdigit() and int(length) > limit + 64 * 1024:
            return JSONResponse({"detail": UPLOAD_TOO_LARGE.format(mb=limit / 1024 / 1024)}, status_code=413)
    return await call_next(request)


# Registered before CORS so CORS wraps it: a 413 still reaches the browser with CORS headers.
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins(),
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-Reviewer-Key"],
    expose_headers=["Retry-After"],
)

APP_NAME = "invoice_agent_app"
# Absolute, so it matches the folder the agent tools allow (agents/adk_tools.py)
# whichever directory the server is started from.
UPLOAD_DIR = Path(__file__).resolve().parent / "data" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

session_service = InMemorySessionService()
runner = Runner(agent=root_agent, app_name=APP_NAME, session_service=session_service)

# The agent's tools are plain functions that block: Gemini extraction, file reads, and
# SQLite transactions that can wait up to 30 s for the write lock. Without this, ADK
# calls them on the event loop, and one tool waiting on the database stalls every other
# request. Each call runs start to finish on one pool thread, which is what the
# thread-local connection in storage/db.py needs.
RUN_CONFIG = RunConfig(tool_thread_pool_config=ToolThreadPoolConfig(max_workers=4))


# Decision fields as root-span attribute names.
_ROOT_ATTRS = {
    "outcome": "decision.outcome",
    "risk_level": "decision.risk_level",
    "vendor": "invoice.vendor",
    "invoice_number": "invoice.number",
    "grand_total": "invoice.total",
}


_PROMPT_PATH = re.compile(r"^Process the invoice at (?P<path>.+)$")


def _image_path_from(prompt: str) -> str | None:
    match = _PROMPT_PATH.match(prompt.strip())
    return match.group("path") if match else None


async def _run_agent(
    prompt: str,
    on_step: Callable[[dict], Awaitable[None]] | None = None,
    *,
    image_path: str | None = None,
    mode: str | None = None,
) -> dict:
    """Run one invoice. Returns the final summary and every tool call and result in
    order; on_step, if given, gets each of those steps as it happens.

    mode (default AGENT_MODE) is "agent", where the model chooses the checks, or
    "pipeline", the fixed sequence in agents/pipeline.py. Either way, a run that ends
    without posting or creating a review task (a budget stopped it, or the model simply
    stopped) is sent to a person by code.

    The run is one trace (root span invoice.process, with ADK's agent, LLM and tool
    spans under it) and one row in the decisions table. The result carries the
    correlation and trace IDs and what the run cost."""
    model = gemini_model_id()
    mode = mode or agent_mode()
    image_path = image_path or _image_path_from(prompt)
    async with async_run_span("invoice.process", **{"gen_ai.request.model": model, "run.mode": mode}) as run:
        log_event("api", "run_started", mode=mode)
        trace: list[dict] = []
        try:
            if mode == "pipeline":
                if image_path is None:
                    raise ValueError("The pipeline needs the invoice image path")
                final_text = await pipeline.run(image_path, _call_tool, on_step, trace)
            else:
                final_text = await _drive_agent(prompt, trace, on_step, model)
                final_text = await _route_unfinished_run(image_path, trace, on_step, run.stats) or final_text
        except Exception as exc:
            stats = run.stats.public()
            run.span.set_attribute("decision.outcome", "error")
            log_event("api", "run_failed", error=type(exc).__name__, **stats)
            await asyncio.to_thread(
                _record_decision, run.correlation_id, run.trace_id, {"outcome": "error"}, stats, model, mode
            )
            raise

        decision = decisions.classify(trace)
        stats = run.stats.public()
        if mode == "pipeline":
            stats["tool_calls"] = sum(1 for s in trace if s["type"] == "tool_call")
        run.span.set_attributes(
            {_ROOT_ATTRS[k]: v for k, v in decision.items() if v is not None}
            | {f"run.{k}": v for k, v in stats.items() if v is not None}
        )
        log_event("api", "run_finished", outcome=decision["outcome"], **stats)
        await asyncio.to_thread(
            _record_decision, run.correlation_id, run.trace_id, decision, stats, model, mode
        )
        return {
            "summary": final_text,
            "trace": trace,
            "mode": mode,
            "correlation_id": run.correlation_id,
            "trace_id": run.trace_id,
            "stats": stats,
        }


async def _call_tool(fn, *args):
    # Off the event loop, like ADK's tool pool: tools block on Gemini and SQLite.
    return await asyncio.to_thread(fn, *args)


def _routed(trace: list[dict]) -> bool:
    for step in trace:
        if step["type"] != "tool_result" or not isinstance(step["result"], dict):
            continue
        if step["name"] == "create_human_review_task" and step["result"].get("task_id"):
            return True
        if step["name"] == "tool_post_to_erp" and step["result"].get("erp_id"):
            return True
    return False


async def _route_unfinished_run(
    image_path: str | None, trace: list[dict], on_step: Callable[[dict], Awaitable[None]] | None, stats
) -> str | None:
    """Every invoice ends posted or in front of a person. If the agent stopped without
    either (its budget ran out, or it just ended its turn), code creates the review task.
    It never posts."""
    if _routed(trace) or image_path is None:
        return None
    if stats.budget_stop:
        reason = f"The agent stopped when its {stats.budget_stop} budget ran out, before deciding."
    else:
        reason = "The agent ended without posting or sending the invoice to review."
    assessed = next(
        (s["result"] for s in reversed(trace) if s["type"] == "tool_result" and s["name"] == "assess_risk"),
        None,
    )
    if isinstance(assessed, dict) and assessed.get("risk_flags"):
        reason += " Flags so far: " + "; ".join(assessed["risk_flags"])
    args = {"image_path": image_path, "reason": reason}
    call = {"type": "tool_call", "name": "create_human_review_task", "args": args, "by": "code"}
    trace.append(call)
    if on_step is not None:
        await on_step(call)
    result = await _call_tool(create_human_review_task, image_path, reason)
    done = {"type": "tool_result", "name": "create_human_review_task", "result": result, "by": "code"}
    trace.append(done)
    if on_step is not None:
        await on_step(done)
    log_event("api", "routed_by_code", budget_stop=stats.budget_stop, task_id=result.get("task_id"))
    return f"Sent to review as {result.get('task_id')}: {reason}"


async def _drive_agent(
    prompt: str, trace: list[dict], on_step: Callable[[dict], Awaitable[None]] | None, model: str
) -> str:
    user_id = "web-user"
    session_id = str(uuid.uuid4())
    await session_service.create_session(app_name=APP_NAME, user_id=user_id, session_id=session_id)
    message = types.Content(role="user", parts=[types.Part(text=prompt)])
    final_text = ""

    async for event in runner.run_async(
        user_id=user_id, session_id=session_id, new_message=message, run_config=RUN_CONFIG
    ):
        if getattr(event, "usage_metadata", None) is not None:
            add_usage(event.usage_metadata, model)
        if event.content and event.content.parts:
            for part in event.content.parts:
                if part.text:
                    final_text = part.text
                step: dict | None = None
                if call := part.function_call:
                    step = {"type": "tool_call", "name": call.name, "args": dict(call.args or {})}
                elif response := part.function_response:
                    step = {"type": "tool_result", "name": response.name, "result": response.response}
                if step is not None:
                    trace.append(step)
                    if on_step is not None:
                        await on_step(step)
    return final_text


def _record_decision(
    correlation_id: str, trace_id: str, decision: dict, stats: dict, model: str, mode: str | None = None
) -> None:
    try:
        decisions.record(
            correlation_id=correlation_id, trace_id=trace_id, stats=stats, model=model, mode=mode, **decision
        )
    except Exception:  # bookkeeping must never fail an invoice run
        log.exception("Couldn't record the decision for run %s", correlation_id)


RATE_LIMIT_DETAIL = "Gemini's rate limit was reached. Wait a minute and try again."


BUSY_DETAIL = "Gemini is busy right now. Try again in a minute."


def _gemini_unavailable(exc: BaseException) -> tuple[int, str] | None:
    """The status and message for a failure that is Gemini's and will pass."""
    if _is_rate_limit(exc):
        return 429, RATE_LIMIT_DETAIL
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, genai_errors.ServerError) and current.code in (503, 504):
            return 503, BUSY_DETAIL
        current = current.__cause__ or current.__context__
    return None


def _is_rate_limit(exc: BaseException) -> bool:
    """Gemini quota errors come wrapped differently by ADK and google-genai, so walk the
    exception chain and look at each error's status code, or Google's RESOURCE_EXHAUSTED
    status. Matching a bare "429" in the message would also catch unrelated errors that
    mention an invoice total or a line number."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        for attr in ("code", "status_code"):
            if getattr(current, attr, None) == 429:
                return True
        text = f"{type(current).__name__} {current}"
        if "RESOURCE_EXHAUSTED" in text or "ResourceExhausted" in text:
            return True
        current = current.__cause__ or current.__context__
    return False


ALLOWED_UPLOAD_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


def _safe_upload_path(client_filename: str | None) -> Path:
    """Never use the client's filename as a path: it could contain '../' and overwrite
    files anywhere the server can write. Only its extension is kept, and only if it is
    an allowed image type; the name itself is a fresh UUID, so uploads can't collide."""
    suffix = Path(client_filename or "").suffix.lower()
    if suffix not in ALLOWED_UPLOAD_SUFFIXES:
        raise HTTPException(
            400, f"Unsupported file type '{suffix or 'none'}'. Upload a PNG, JPEG or WebP image."
        )
    return UPLOAD_DIR / f"{uuid.uuid4().hex}{suffix}"


def _save_upload(file: UploadFile) -> Path:
    dest_path = _safe_upload_path(file.filename)
    limit = max_upload_bytes()
    written = 0
    try:
        with open(dest_path, "wb") as f:
            while chunk := file.file.read(1024 * 1024):
                written += len(chunk)
                if written > limit:
                    raise HTTPException(413, UPLOAD_TOO_LARGE.format(mb=limit / 1024 / 1024))
                f.write(chunk)
    except BaseException:
        dest_path.unlink(missing_ok=True)
        raise
    if written == 0:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(400, "The uploaded file is empty.")
    return dest_path


def _invoice_prompt(path: Path) -> str:
    return f"Process the invoice at {path.as_posix()}"


@app.post("/api/process-invoice", dependencies=[Depends(limit_gemini_calls)])
async def process_invoice(file: UploadFile = File(...)):
    """Runs the agent and answers when it's done. The UI uses /api/jobs instead."""
    dest_path = _save_upload(file)
    try:
        return await _run_agent(_invoice_prompt(dest_path))
    except Exception as exc:
        if problem := _gemini_unavailable(exc):
            raise HTTPException(*problem) from exc
        raise


# --- background jobs, streamed over server-sent events --------------------------------

jobs = JobRegistry(max_concurrent=int(os.environ.get("MAX_CONCURRENT_JOBS", "2")))


def _job_error(exc: BaseException) -> dict:
    """What a failed job reports to the browser. Only Gemini being busy or
    out of quota is spelled out; anything else is logged here and reported generically,
    so internals don't leak."""
    if problem := _gemini_unavailable(exc):
        return {"status": problem[0], "detail": problem[1]}
    log.error("Invoice job failed", exc_info=exc)
    return {"status": 500, "detail": "The agent couldn't finish this invoice. Try again."}


@app.post("/api/jobs", status_code=202, dependencies=[Depends(limit_gemini_calls)])
async def start_job(file: UploadFile = File(...)):
    """Starts processing an invoice and answers at once with the job's id. Follow it at
    /api/jobs/{job_id}/events (live) or /api/jobs/{job_id} (polling)."""
    dest_path = _save_upload(file)
    prompt = _invoice_prompt(dest_path)
    # Looked up at call time, so tests can swap _run_agent for a fake.
    job = jobs.start(lambda on_step: _run_agent(prompt, on_step), _job_error)
    return {"job_id": job.id}


def _get_job(job_id: str):
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "No such job. Finished jobs are kept for 15 minutes.")
    return job


@app.get("/api/jobs/{job_id}")
async def job_status(job_id: str):
    return _get_job(job_id).public()


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str):
    """Server-sent events: one `step` per tool call or result (past ones first), then
    `done` with {summary, trace} or `error` with {status, detail}."""
    job = _get_job(job_id)

    async def stream():
        async for event, data in jobs.events(job):
            yield ": keepalive\n\n" if event == "keepalive" else _sse(event, data)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class PolicyQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


@app.post("/api/ask-policy", dependencies=[Depends(limit_gemini_calls)])
def ask_policy(payload: PolicyQuestion):
    try:
        result = answer_policy_question(payload.question)
    except Exception as exc:
        if problem := _gemini_unavailable(exc):
            raise HTTPException(*problem) from exc
        raise
    return {"answer": result.answer, "citations": result.citations}


def _reviewer_keys() -> dict[str, str]:
    """REVIEWER_KEYS in .env: comma-separated name:key pairs, e.g. "alice:k1,bob:k2"."""
    keys = {}
    for pair in os.environ.get("REVIEWER_KEYS", "").split(","):
        name, sep, key = pair.strip().partition(":")
        if sep and name.strip() and key.strip():
            keys[key.strip()] = name.strip()
    return keys


def require_reviewer(x_reviewer_key: str | None = Header(default=None)) -> str:
    """Returns the reviewer's name. Fails closed: with no keys configured, nobody can review."""
    keys = _reviewer_keys()
    if not keys:
        raise HTTPException(503, "Review is disabled: set REVIEWER_KEYS in the server's .env")
    if x_reviewer_key:
        for key, name in keys.items():
            if secrets.compare_digest(x_reviewer_key.encode(), key.encode()):
                return name
    raise HTTPException(401, "Missing or invalid reviewer key")


@app.get("/api/review-queue")
def review_queue(reviewer: str = Depends(require_reviewer)):
    return get_pending_tasks()


class ReviewAction(BaseModel):
    task_id: str


@app.post("/api/review-queue/approve")
def approve(payload: ReviewAction, reviewer: str = Depends(require_reviewer)):
    with run_span(
        "review.approve", **{"review.task_id": payload.task_id, "review.reviewer": reviewer}
    ) as run:
        try:
            return {**approve_task(payload.task_id, reviewer), "correlation_id": run.correlation_id}
        except ReviewError as e:
            raise HTTPException(e.status, str(e)) from e


@app.post("/api/review-queue/reject")
def reject(payload: ReviewAction, reviewer: str = Depends(require_reviewer)):
    with run_span("review.reject", **{"review.task_id": payload.task_id, "review.reviewer": reviewer}) as run:
        try:
            return {**reject_task(payload.task_id, reviewer), "correlation_id": run.correlation_id}
        except ReviewError as e:
            raise HTTPException(e.status, str(e)) from e


def _utc_timestamp(value: str) -> str:
    """An ISO 8601 time as the database stores it (UTC, milliseconds, Z)."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(400, "since must be an ISO 8601 time, e.g. 2026-12-01T00:00:00Z") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


@app.get("/api/metrics")
def metrics(since: str | None = None):
    """How invoices were routed and what runs cost: counts and averages only, no invoice
    content. ?since=2026-12-01T00:00:00Z limits it to a period."""
    return decisions.summary(_utc_timestamp(since) if since else None)


@app.get("/api/health")
def health():
    return {"status": "ok"}
