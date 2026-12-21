"""Settings shared by the agent, the extractor and the policy QA, read from .env."""

import os

from dotenv import load_dotenv

load_dotenv()

DEFAULT_GEMINI_MODEL_ID = "gemini-3.5-flash-lite"


def gemini_model_id() -> str:
    """One model setting for everything that calls Gemini: GEMINI_MODEL_ID in .env."""
    return os.environ.get("GEMINI_MODEL_ID") or DEFAULT_GEMINI_MODEL_ID


AGENT_MODES = ("agent", "pipeline")
DEFAULT_AGENT_MODE = "agent"


def agent_mode() -> str:
    """AGENT_MODE: "agent" lets the model choose which checks to run; "pipeline" runs
    the fixed extract -> assess -> post-or-review sequence in code."""
    mode = (os.environ.get("AGENT_MODE") or DEFAULT_AGENT_MODE).strip().lower()
    if mode not in AGENT_MODES:
        raise ValueError(f"AGENT_MODE must be one of {AGENT_MODES}, not {mode!r}")
    return mode


def _int_env(name: str, default: int) -> int:
    value = os.environ.get(name)
    return int(value) if value else default


def agent_budgets() -> dict[str, int]:
    """Per-run limits on the agent. 0 turns a limit off."""
    return {
        "steps": _int_env("AGENT_MAX_STEPS", 15),
        "tokens": _int_env("AGENT_MAX_TOKENS", 60_000),
        "seconds": _int_env("AGENT_MAX_SECONDS", 120),
    }
