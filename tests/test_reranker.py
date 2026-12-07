from rag import reranker
from rag.retriever import PolicyChunk


class _FakeCrossEncoder:
    def __init__(self, score_map):
        self._score_map = score_map

    def predict(self, pairs):
        return [self._score_map[chunk_text] for _, chunk_text in pairs]


def test_rerank_sorts_by_score_descending_and_truncates(monkeypatch):
    chunks = [
        PolicyChunk(
            chunk_id="a", text="text a", doc_title="Doc A", version="1.0", metadata={"heading": "H_A"}
        ),
        PolicyChunk(
            chunk_id="b", text="text b", doc_title="Doc B", version="1.0", metadata={"heading": "H_B"}
        ),
        PolicyChunk(
            chunk_id="c", text="text c", doc_title="Doc C", version="1.0", metadata={"heading": "H_C"}
        ),
    ]
    fake_scores = {"text a": -8.2, "text b": 3.1, "text c": -1.0}
    monkeypatch.setattr(reranker, "_get_reranker", lambda: _FakeCrossEncoder(fake_scores))

    result = reranker.rerank("some query", chunks, top_k=2)

    assert [c.doc_title for c in result] == ["Doc B", "Doc C"]
    assert result[0].score == 3.1
    assert result[1].score == -1.0


def test_rerank_empty_chunks_returns_empty(monkeypatch):
    monkeypatch.setattr(reranker, "_get_reranker", lambda: _FakeCrossEncoder({}))
    assert reranker.rerank("query", [], top_k=3) == []
