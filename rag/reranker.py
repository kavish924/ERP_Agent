import os

from dotenv import load_dotenv
from sentence_transformers import CrossEncoder

load_dotenv()
from .retriever import PolicyChunk

_reranker = None


def _get_reranker() -> CrossEncoder:
    global _reranker
    if _reranker is None:
        _reranker = CrossEncoder(os.environ.get("RERANKER_MODEL_ID", "BAAI/bge-reranker-base"))
    return _reranker


def rerank(query: str, chunks: list[PolicyChunk], top_k: int = 3) -> list[PolicyChunk]:
    if not chunks:
        return []

    reranker = _get_reranker()
    pairs = [(query, chunk.text) for chunk in chunks]
    scores = reranker.predict(pairs)

    scored_chunks = list(zip(chunks, scores, strict=True))
    scored_chunks.sort(key=lambda pair: pair[1], reverse=True)

    reranked = []
    for chunk, score in scored_chunks[:top_k]:
        chunk.score = float(score)
        reranked.append(chunk)
    return reranked
