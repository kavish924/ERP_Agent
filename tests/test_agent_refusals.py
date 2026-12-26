"""The real ADK runner with a scripted model in place of Gemini: when a tool refuses, the
agent is told so and the run carries on to a person, instead of crashing."""

import asyncio
from pathlib import Path

import pytest
from google.adk.models import BaseLlm, LlmResponse
from google.genai import types

import api_server
from agents import adk_agent, adk_tools
from erp import mock_erp
from observability import decisions
from tests.test_agentic import _invoice


class ScriptedModel(BaseLlm):
    """Replays tool calls, one per turn, and keeps what each tool answered."""

    model: str = "scripted"
    calls: list = []
    answers: list = []

    async def generate_content_async(self, llm_request, stream=False):
        for part in llm_request.contents[-1].parts or []:
            if part.function_response:
                self.answers.append((part.function_response.name, part.function_response.response))
        turn = len(self.answers)
        if turn < len(self.calls):
            name, args = self.calls[turn]
            part = types.Part(function_call=types.FunctionCall(name=name, args=args))
        else:
            part = types.Part(text="Done.")
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


@pytest.fixture()
def run(monkeypatch, tmp_path):
    folder = tmp_path / "invoice folder"  # the space matters: see test_path_with_a_space
    folder.mkdir()
    image = folder / "inv.png"
    image.write_bytes(b"image-bytes")
    monkeypatch.setattr(adk_tools, "ALLOWED_IMAGE_DIRS", [tmp_path])

    def _run(invoice, calls, mode="agent"):
        monkeypatch.setattr(adk_tools, "gemini_extract_invoice", lambda path: invoice)
        path = Path(image).as_posix()
        model = ScriptedModel(
            calls=[(name, {"image_path": path, **args}) for name, args in calls], answers=[]
        )
        monkeypatch.setattr(adk_agent.root_agent, "model", model)
        result = asyncio.run(api_server._run_agent(f"Process the invoice at {path}", mode=mode))
        return result, model.answers

    return _run


def test_a_refused_post_goes_back_to_the_agent_which_sends_it_to_review(run):
    result, answers = run(
        _invoice(po_number=None),
        [("tool_post_to_erp", {}), ("create_human_review_task", {"reason": "no PO on the invoice"})],
    )
    assert answers[0][0] == "tool_post_to_erp" and "Refused" in answers[0][1]["error"]
    assert decisions.classify(result["trace"])["outcome"] == "escalated"
    assert mock_erp.get_posted_count() == 0


def test_code_sends_it_to_review_if_the_agent_gives_up_after_a_refusal(run):
    result, _ = run(_invoice(po_number=None), [("tool_post_to_erp", {})])
    assert result["trace"][-1]["by"] == "code"
    assert decisions.classify(result["trace"])["outcome"] == "escalated"
    assert mock_erp.get_posted_count() == 0


def test_a_path_the_tools_may_not_read_is_refused_without_ending_the_run(run):
    result, answers = run(_invoice(), [("assess_risk", {"image_path": "C:/Windows/win.ini"})])
    assert "error" in answers[0][1]
    assert decisions.classify(result["trace"])["outcome"] == "escalated"


def test_other_tool_failures_still_fail_the_run(run, monkeypatch):
    monkeypatch.setattr(adk_tools, "_assess", lambda invoice: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        run(_invoice(), [("assess_risk", {})])


def test_path_with_a_space_works_in_pipeline_mode(run):
    result, _ = run(_invoice(), [], mode="pipeline")
    assert decisions.classify(result["trace"])["outcome"] == "auto_posted"
