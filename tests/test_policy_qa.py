from rag import policy_qa
from rag.retriever import PolicyChunk


class _FakeGeminiClient:
    """Stands in for google.genai.Client: client.models.generate_content(...).text"""

    def __init__(self, text):
        self.models = self
        self._text = text

    def generate_content(self, model, contents):
        return type("Response", (), {"text": self._text})()


def _chunk(doc_title, heading, text, score):
    return PolicyChunk(
        chunk_id=f"{doc_title}::{heading}",
        text=text,
        doc_title=doc_title,
        version="1.0",
        score=score,
        metadata={"heading": heading},
    )


def test_build_context_formats_citations_correctly():
    chunks = [
        _chunk("Approval Policy", "No-PO Handling", "Invoices without a PO must be reviewed.", 3.0),
        _chunk("Exception Policy", "Under-Receipt", "Under-receipt must never be auto-approved.", 2.0),
    ]
    context = policy_qa._build_context(chunks)
    assert "[1] Approval Policy — No-PO Handling" in context
    assert "[2] Exception Policy — Under-Receipt" in context


def test_refuses_when_nothing_clears_threshold(monkeypatch):
    """Nothing clears RELEVANCE_SCORE_THRESHOLD -> must refuse WITHOUT ever calling the
    LLM. This is the core no-hallucination guardrail."""
    low_score_chunks = [_chunk("Irrelevant Doc", "Unrelated Section", "unrelated text", -9.0)]

    monkeypatch.setattr(policy_qa, "retrieve", lambda question, top_k=5: low_score_chunks)
    monkeypatch.setattr(policy_qa, "rerank", lambda question, chunks, top_k=3: low_score_chunks)

    def fail_if_called(*args, **kwargs):
        raise AssertionError("LLM should never be called when nothing clears the relevance threshold")

    monkeypatch.setattr(policy_qa, "_get_client", fail_if_called)

    result = policy_qa.answer_policy_question("what is the office dress code policy")
    assert result.answer == "No policy found for this question."
    assert result.citations == []


def test_answers_and_cites_when_relevant_chunks_found(monkeypatch):
    relevant_chunks = [
        _chunk("Approval Policy", "No-PO Handling", "Invoices without a PO must be reviewed.", 3.0)
    ]

    monkeypatch.setattr(policy_qa, "retrieve", lambda question, top_k=5: relevant_chunks)
    monkeypatch.setattr(policy_qa, "rerank", lambda question, chunks, top_k=3: relevant_chunks)
    monkeypatch.setattr(
        policy_qa,
        "_get_client",
        lambda: _FakeGeminiClient("No-PO invoices must always be routed to human review."),
    )

    result = policy_qa.answer_policy_question("what happens with no PO invoices")
    assert "human review" in result.answer.lower()
    assert result.citations[0]["doc_title"] == "Approval Policy"
