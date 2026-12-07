"""Settings shared by the agent, the extractor and the policy QA, read from .env."""

import os

from dotenv import load_dotenv

load_dotenv()

DEFAULT_GEMINI_MODEL_ID = "gemini-3.5-flash-lite"


def gemini_model_id() -> str:
    """One model setting for everything that calls Gemini: GEMINI_MODEL_ID in .env."""
    return os.environ.get("GEMINI_MODEL_ID") or DEFAULT_GEMINI_MODEL_ID
