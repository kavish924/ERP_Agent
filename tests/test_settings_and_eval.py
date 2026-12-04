import asyncio

import settings
from evaluation import agent_eval
from storage import db


def test_model_id_comes_from_env(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL_ID", "some-model")
    assert settings.gemini_model_id() == "some-model"
    monkeypatch.setenv("GEMINI_MODEL_ID", "")
    assert settings.gemini_model_id() == settings.DEFAULT_GEMINI_MODEL_ID


def test_agent_uses_the_shared_model_setting():
    from agents.adk_agent import root_agent
    assert root_agent.model == settings.gemini_model_id()


def test_eval_runs_on_isolated_state_and_restores_paths(monkeypatch):
    before = db.DB_PATH
    seen = {}

    async def fake_score():
        seen["path"] = db.DB_PATH
        from risk import duplicate_check
        assert not duplicate_check.check_duplicate(type("I", (), {
            "vendor_name": "a", "invoice_number": "b", "grand_total": 1.0})())
        return {"escalation_accuracy": 1.0, "n_cases": 0, "results": []}
    monkeypatch.setattr(agent_eval, "_score_cases", fake_score)

    asyncio.run(agent_eval.score_agent_escalation())

    assert seen["path"].name == "app.db" and "agent_eval_" in str(seen["path"])
    assert not seen["path"].exists()  # temp dir cleaned up
    assert db.DB_PATH == before
