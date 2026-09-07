
# pyrefly: ignore [missing-import]
from .extraction_eval import score_extraction
from .rag_eval import score_rag
from .agent_eval import score_agent_escalation


def run_all() -> dict:
    scorecard = {
        "extraction": score_extraction(),
        "rag": score_rag(),
        "agent_escalation": score_agent_escalation(),
    }
    return scorecard


def print_scorecard(scorecard: dict) -> None:
    print("=" * 50)
    print("EVALUATION SCORECARD")
    print("=" * 50)
    print(f"Extraction overall F1:        {scorecard['extraction'].get('overall_f1', 'N/A')}")
    print(f"RAG Recall@K:                 {scorecard['rag'].get('recall_at_k', 'N/A')}")
    print(f"RAG citation correctness:     {scorecard['rag'].get('citation_correctness', 'N/A')}")
    print(f"Agent escalation accuracy:    {scorecard['agent_escalation'].get('escalation_accuracy', 'N/A')}")
    print("=" * 50)


if __name__ == "__main__":
    print_scorecard(run_all())
