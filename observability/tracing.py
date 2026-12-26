"""Traces, structured logs and refusal records for one invoice run.

Every invoice run (and every review decision) gets a correlation ID and one
OpenTelemetry trace. Its root span holds the decision; under it sit the spans ADK
emits on its own (invoke_agent, call_llm with token counts, execute_tool) and ours
(gemini.extract_invoice, gemini.policy_answer, rag.*, erp.post). log_event writes one
JSON line per step with the same correlation and trace IDs, so a log line leads to
its trace and back.

Exporting is off unless configured: OTEL_EXPORTER_OTLP_ENDPOINT sends spans to any
OTLP collector (Jaeger locally, Cloud Trace or Langfuse in production), and
OTEL_TRACES_CONSOLE=1 prints them. Prompt and response text stays out of spans unless
OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT is set, because invoice text can
carry injection payloads.
"""

import asyncio
import json
import logging
import os
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

logger = logging.getLogger("invoice_agent")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

tracer = trace.get_tracer("invoice_agent")

# ADK's own switch for putting prompts and responses on spans. Off unless the operator
# turns it on, so it's set before ADK reads it.
os.environ.setdefault("OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT", "false")
os.environ.setdefault("ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS", "false")

_provider: TracerProvider | None = None


def setup_tracing() -> TracerProvider:
    """Install the tracer provider once per process. Safe to call more than once."""
    global _provider
    if _provider is not None:
        return _provider
    provider = TracerProvider(resource=Resource.create({"service.name": "invoice-agent-api"}))
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    if os.environ.get("OTEL_TRACES_CONSOLE") == "1":
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    trace.set_tracer_provider(provider)
    _provider = provider
    return provider


# --- per-run state ---------------------------------------------------------------


@dataclass
class RunStats:
    """What one run cost. Filled in by the Gemini call sites and ADK's events."""

    started: float = field(default_factory=time.monotonic)
    gemini_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_hits: int = 0
    tool_calls: int = 0
    # Which budget stopped the agent ("steps", "tokens" or "seconds"), if one did.
    budget_stop: str | None = None
    models: set[str] = field(default_factory=set)
    # Audit rows waiting to be written. A refusal usually happens inside a database
    # transaction that it is about to roll back, so the row is written after the run.
    pending_events: list[dict[str, Any]] = field(default_factory=list)

    def public(self) -> dict[str, Any]:
        return {
            "seconds": round(time.monotonic() - self.started, 2),
            "gemini_calls": self.gemini_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_hits": self.cache_hits,
            "tool_calls": self.tool_calls,
            "budget_stop": self.budget_stop,
        }


@dataclass
class Run:
    kind: str
    correlation_id: str
    trace_id: str
    span: trace.Span
    stats: RunStats


_correlation_id: ContextVar[str | None] = ContextVar("correlation_id", default=None)
_stats: ContextVar[RunStats | None] = ContextVar("run_stats", default=None)


def new_correlation_id() -> str:
    return uuid.uuid4().hex


def current_correlation_id() -> str | None:
    return _correlation_id.get()


def current_stats() -> RunStats | None:
    return _stats.get()


def _trace_id(span: trace.Span) -> str:
    ctx = span.get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else ""


@contextmanager
def _start_run(kind: str, attrs: dict[str, Any]) -> Iterator[Run]:
    cid = new_correlation_id()
    stats = RunStats()
    cid_token, stats_token = _correlation_id.set(cid), _stats.set(stats)
    try:
        with tracer.start_as_current_span(kind, attributes={"correlation_id": cid, **_attrs(attrs)}) as span:
            yield Run(kind, cid, _trace_id(span), span, stats)
    finally:
        _correlation_id.reset(cid_token)
        _stats.reset(stats_token)


@contextmanager
def run_span(kind: str, **attrs: Any) -> Iterator[Run]:
    """A traced run in sync code (e.g. a review request). Queued audit rows are written
    when it ends, after every database transaction inside it has closed."""
    with _start_run(kind, attrs) as run:
        try:
            yield run
        finally:
            flush_events(run)


@asynccontextmanager
async def async_run_span(kind: str, **attrs: Any) -> AsyncIterator[Run]:
    """The same for async code: the audit write runs on a worker thread, so the event
    loop never waits on the database lock."""
    with _start_run(kind, attrs) as run:
        try:
            yield run
        finally:
            await asyncio.to_thread(flush_events, run)


def flush_events(run: Run) -> None:
    if not run.stats.pending_events:
        return
    from observability import decisions

    events, run.stats.pending_events = run.stats.pending_events, []
    try:
        decisions.record_events(events)
    except Exception:  # never let bookkeeping turn a finished run into a failure
        logger.exception("Couldn't write %d audit events", len(events))


# --- events ------------------------------------------------------------------------


def _attrs(fields: dict[str, Any]) -> dict[str, Any]:
    """Span attributes accept only scalars and lists of them."""
    out: dict[str, Any] = {}
    for key, value in fields.items():
        if value is None:
            continue
        if isinstance(value, (str, bool, int, float)):
            out[key] = value
        elif isinstance(value, (list, tuple)) and all(isinstance(v, (str, bool, int, float)) for v in value):
            out[key] = list(value)
        else:
            out[key] = json.dumps(value, default=str)
    return out


def log_event(stage: str, event: str, **fields: Any) -> None:
    """One JSON log line, and the same as an event on the current span."""
    span = trace.get_current_span()
    ctx = span.get_span_context()
    record = {
        "correlation_id": _correlation_id.get(),
        "trace_id": format(ctx.trace_id, "032x") if ctx.is_valid else None,
        "span_id": format(ctx.span_id, "016x") if ctx.is_valid else None,
        "stage": stage,
        "event": event,
        "timestamp": time.time(),
        **fields,
    }
    logger.info(json.dumps(record, default=str))
    span.add_event(f"{stage}.{event}", attributes=_attrs(fields))


def record_refusal(stage: str, reason: str, **fields: Any) -> None:
    """A guardrail said no. Logged and put on the span now; the audit row is written
    when the run ends (outside a run, e.g. a script calling a tool, it's only logged)."""
    log_event(stage, "refused", reason=reason, **fields)
    span = trace.get_current_span()
    span.set_attribute("refusal.stage", stage)
    span.set_attribute("refusal.reason", reason)
    queue_event(stage, "refused", reason, **fields)


def queue_event(stage: str, event: str, reason: str | None = None, **fields: Any) -> None:
    stats = _stats.get()
    if stats is None:
        return
    ctx = trace.get_current_span().get_span_context()
    stats.pending_events.append(
        {
            "correlation_id": _correlation_id.get(),
            "trace_id": format(ctx.trace_id, "032x") if ctx.is_valid else None,
            "stage": stage,
            "event": event,
            "reason": reason,
            "detail": fields,
        }
    )


# --- Gemini usage ------------------------------------------------------------------


def add_usage(usage: Any, model: str | None = None) -> None:
    """Count one Gemini call's tokens toward the current run (ADK events and direct
    google-genai responses both carry a usage_metadata of the same shape)."""
    stats = _stats.get()
    input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
    output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
    if stats is not None:
        stats.gemini_calls += 1
        stats.input_tokens += input_tokens
        stats.output_tokens += output_tokens
        if model:
            stats.models.add(model)
    return None


def record_gemini_usage(response: Any, model: str) -> None:
    """For our own direct Gemini calls: count them and put the usage on the span."""
    usage = getattr(response, "usage_metadata", None)
    add_usage(usage, model)
    span = trace.get_current_span()
    span.set_attribute("gen_ai.request.model", model)
    if usage is not None:
        span.set_attribute("gen_ai.usage.input_tokens", int(getattr(usage, "prompt_token_count", 0) or 0))
        span.set_attribute(
            "gen_ai.usage.output_tokens", int(getattr(usage, "candidates_token_count", 0) or 0)
        )
