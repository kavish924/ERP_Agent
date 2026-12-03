import asyncio

import settings
from erp import mock_erp
from evaluation import agent_eval
from review import review_queue
from risk import duplicate_check


def test_model_id_comes_from_env(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL_ID", "some-model")
    assert settings.gemini_model_id() == "some-model"
    monkeypatch.setenv("GEMINI_MODEL_ID", "")
    assert settings.gemini_model_id() == settings.DEFAULT_GEMINI_MODEL_ID


def test_agent_uses_the_shared_model_setting():
    from agents.adk_agent import root_agent
    assert root_agent.model == settings.gemini_model_id()


def test_eval_runs_on_isolated_state_and_restores_paths(monkeypatch):
    before = (duplicate_check.PROCESSED_INVOICES_PATH, review_queue.REVIEW_TASKS_PATH,
              mock_erp.POSTED_INVOICES_PATH)
    seen = {}

    async def fake_score():
        seen["paths"] = (duplicate_check.PROCESSED_INVOICES_PATH, review_queue.REVIEW_TASKS_PATH,
                         mock_erp.POSTED_INVOICES_PATH)
        duplicate_check.PROCESSED_INVOICES_PATH.write_text("[]")
        return {"escalation_accuracy": 1.0, "n_cases": 0, "results": []}
    monkeypatch.setattr(agent_eval, "_score_cases", fake_score)

    asyncio.run(agent_eval.score_agent_escalation())

    assert all(p.name.startswith(("processed", "review", "erp")) for p in seen["paths"])
    assert all("agent_eval_" in str(p) for p in seen["paths"])
    assert not seen["paths"][0].exists()  # temp dir cleaned up
    after = (duplicate_check.PROCESSED_INVOICES_PATH, review_queue.REVIEW_TASKS_PATH,
             mock_erp.POSTED_INVOICES_PATH)
    assert after == before
