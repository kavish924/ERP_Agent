"""Step, token and time budgets for one agent run, and what happens when a tool refuses,
through ADK's callbacks.

Out of budget, the agent gets no more tool calls and no more model turns: the tool
callback answers in place of the tool, and the model callback answers in place of the
model, which ends the run. Stopping never posts anything. api_server then sends the
invoice to a person (see _route_unfinished_run), so a stopped run is escalated."""

import time
from typing import Any

from google.adk.models.llm_response import LlmResponse
from google.genai import types

from observability.tracing import current_stats, log_event, record_refusal
from settings import agent_budgets


def exceeded() -> str | None:
    """Which budget the current run has used up, if any."""
    stats = current_stats()
    if stats is None:
        return None
    if stats.budget_stop:
        return stats.budget_stop
    limits = agent_budgets()
    used = {
        "steps": stats.tool_calls,
        "tokens": stats.input_tokens + stats.output_tokens,
        "seconds": time.monotonic() - stats.started,
    }
    for name in ("steps", "tokens", "seconds"):
        if limits[name] and used[name] >= limits[name]:
            stats.budget_stop = name
            record_refusal("budget", f"{name}_exhausted", limit=limits[name], used=round(used[name], 1))
            log_event("budget", "stopped", budget=name, limit=limits[name])
            return name
    return None


def before_tool(tool: Any, args: dict[str, Any], tool_context: Any) -> dict[str, Any] | None:
    stop = exceeded()
    if stop:
        return {"error": f"Not run: this run's {stop} budget is used up. A person will review the invoice."}
    stats = current_stats()
    if stats is not None:
        stats.tool_calls += 1
    return None


def on_tool_error(
    tool: Any, args: dict[str, Any], tool_context: Any, error: Exception
) -> dict[str, Any] | None:
    """A tool that says no is an answer, not a crash: hand the refusal back, so the agent
    can send the invoice to a person. Without this ADK re-raises it and the run ends with
    no review task. Anything else (a Gemini outage, a bug) still fails the run."""
    if isinstance(error, PermissionError | FileNotFoundError):
        return {"error": str(error)}
    return None


def before_model(callback_context: Any, llm_request: Any) -> LlmResponse | None:
    stop = exceeded()
    if not stop:
        return None
    return LlmResponse(
        content=types.Content(
            role="model",
            parts=[
                types.Part(text=f"Stopped: the {stop} budget for this invoice is used up. Sent to a person.")
            ],
        )
    )
