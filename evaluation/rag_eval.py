import json
from pathlib import Path

from rag.policy_qa import answer_policy_question
from rag.retriever import retrieve

GOLDEN_PATH = Path(__file__).parent.parent / "data" / "eval" / "rag_qa_golden.json"


def load_golden() -> list[dict]:
    return json.loads(GOLDEN_PATH.read_text())["examples"]


def score_rag(top_k: int = 5) -> dict:
    golden = load_golden()

    recall_hits = 0
    citation_hits = 0
    answer_contains_hits = 0
    per_example = []

    for example in golden:
        question = example["question"]
        expected_doc = example["expected_source_doc"]
        expected_substring = example.get("expected_answer_contains", "")

        retrieved = retrieve(question, top_k=top_k)
        retrieved_docs = {c.doc_title for c in retrieved}
        recall_hit = expected_doc in retrieved_docs
        recall_hits += int(recall_hit)

        try:
            cited = answer_policy_question(question)
        except Exception as e:
            per_example.append({"question": question, "error": str(e), "recall_hit": recall_hit})
            continue

        cited_docs = {c["doc_title"] for c in cited.citations}
        citation_hit = expected_doc in cited_docs
        citation_hits += int(citation_hit)

        answer_hit = expected_substring.lower() in cited.answer.lower() if expected_substring else True
        answer_contains_hits += int(answer_hit)

        per_example.append(
            {
                "question": question,
                "recall_hit": recall_hit,
                "citation_hit": citation_hit,
                "answer_contains_hit": answer_hit,
                "answer": cited.answer,
                "citations": list(cited_docs),
            }
        )

    n = len(golden)
    return {
        "recall_at_k": recall_hits / n if n else None,
        "citation_correctness": citation_hits / n if n else None,
        "answer_quality": answer_contains_hits / n if n else None,
        "n_examples": n,
        "per_example": per_example,
    }


if __name__ == "__main__":
    import pprint

    pprint.pprint(score_rag())
