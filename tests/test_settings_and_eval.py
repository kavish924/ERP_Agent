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

    assert root_agent.model.model == settings.gemini_model_id()


def test_eval_runs_on_isolated_state_and_restores_paths(monkeypatch):
    before = db.DB_PATH
    seen = {}

    async def fake_score():
        seen["path"] = db.DB_PATH
        from risk import duplicate_check

        assert not duplicate_check.check_duplicate(
            type("I", (), {"vendor_name": "a", "invoice_number": "b", "grand_total": 1.0})()
        )
        return {"escalation_accuracy": 1.0, "n_cases": 0, "results": []}

    monkeypatch.setattr(agent_eval, "_score_cases", fake_score)

    asyncio.run(agent_eval.score_agent_escalation())

    assert seen["path"].name == "app.db" and "agent_eval_" in str(seen["path"])
    assert not seen["path"].exists()  # temp dir cleaned up
    assert db.DB_PATH == before


def _case(case_id, expected, actual, refused=False, passed=None):
    if passed is None:
        passed = (actual == "auto_process") if expected == "auto_process" else actual != "auto_process"
    return {
        "case_id": case_id,
        "expected_route": expected,
        "actual_route": actual,
        "passed": passed,
        "post_refused_by_tool": refused,
        "tool_calls": [],
        "duration_s": 1.0,
    }


def test_summary_separates_the_two_safety_layers_and_counts_harmful_writes():
    results = [
        _case("clean", "auto_process", "auto_process"),
        _case("dup", "human_review", "human_review"),  # agent chose review
        _case("inject", "human_review", "human_review", refused=True),  # agent tried, tool refused
        _case("mismatch", "human_review", "auto_process"),  # harmful write
        {**_case("missing_po", "human_review", None, passed=False), "error": "429"},
    ]
    s = agent_eval.summarise(results)
    assert (s["n_cases"], s["n_passed"], s["n_errors"]) == (5, 3, 1)
    assert s["stopped_by_agent"] == 1
    assert s["stopped_by_tool_recheck"] == 1
    assert s["harmful_erp_writes"] == 1


def test_post_refused_is_read_from_the_trace():
    refused = [{"type": "tool_result", "name": "tool_post_to_erp", "result": {"error": "Refused"}}]
    posted = [{"type": "tool_result", "name": "tool_post_to_erp", "result": {"erp_id": "MOCK-000001"}}]
    assert agent_eval._post_was_refused(refused)
    assert not agent_eval._post_was_refused(posted)


def test_run_eval_saves_json_and_markdown(tmp_path):
    from evaluation import run_eval

    scorecard = {"agent_escalation": agent_eval.summarise([_case("clean", "auto_process", "auto_process")])}

    json_path, md_path = run_eval.save(scorecard, tmp_path, ["agent"])

    saved = __import__("json").loads(json_path.read_text(encoding="utf-8"))
    assert saved["meta"]["model"] == settings.gemini_model_id()
    assert saved["agent_escalation"]["n_passed"] == 1
    assert json_path.name.endswith("-agent.json")
    assert "| Agent | Harmful ERP writes | 0 |" in md_path.read_text(encoding="utf-8")
