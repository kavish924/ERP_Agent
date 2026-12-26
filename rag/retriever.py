"""
Hybrid retrieval: dense embeddings (bge-base-en-v1.5 via Chroma) + BM25 sparse retrieval,
fused with reciprocal rank fusion (RRF). Reranking happens in reranker.py after this step.

Reads config directly from environment (no app.config dependency — that module was
removed when the project moved from Gradio to the ADK/Next.js architecture).
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

os.environ["ANONYMIZED_TELEMETRY"] = "False"

import chromadb
from dotenv import load_dotenv
from rank_bm25 import BM25Okapi
from sentence_transformers import SentenceTransformer

from .ingest import ingest_all

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent

_embedder = None
_chroma_client = None
_collection = None
_bm25 = None
_bm25_corpus_chunks: list[dict] = []


@dataclass
class PolicyChunk:
    chunk_id: str
    text: str
    doc_title: str
    version: str
    score: float = 0.0
    metadata: dict = field(default_factory=dict)


def _get_embedder() -> SentenceTransformer:
    global _embedder
    if _embedder is None:
        model_id = os.environ.get("EMBEDDING_MODEL_ID", "BAAI/bge-base-en-v1.5")
        _embedder = SentenceTransformer(model_id)
    return _embedder


def _get_collection():
    global _chroma_client, _collection
    if _collection is None:
        # Relative to the project, not the working directory: an MCP client starts the
        # server from wherever it likes, and would silently get a new, empty index.
        persist_dir = str(PROJECT_ROOT / os.environ.get("CHROMA_PERSIST_DIR", "data/chroma"))
        _chroma_client = chromadb.PersistentClient(path=persist_dir)
        _collection = _chroma_client.get_or_create_collection("policies")
    return _collection


def _ensure_bm25_index() -> None:
    """BM25 is kept in memory only (unlike Chroma, which persists to disk), so it needs
    to be rebuilt at the start of any fresh process. Cheap — just tokenizing text, no
    model call — so lazy initialization on first use is fine."""
    global _bm25, _bm25_corpus_chunks
    if _bm25 is not None:
        return
    chunks = ingest_all()
    if not chunks:
        raise RuntimeError("No policy chunks found — add .md files to data/policies/")
    _bm25_corpus_chunks = chunks
    tokenized = [c["text"].lower().split() for c in chunks]
    _bm25 = BM25Okapi(tokenized)


def build_index() -> int:
    """Chunk all policy docs, embed them, upsert into Chroma (persists to disk), and
    (re)build the in-memory BM25 index. Call this once after policy docs change."""
    chunks = ingest_all()
    if not chunks:
        raise RuntimeError("No policy chunks found — add .md files to data/policies/")

    embedder = _get_embedder()
    collection = _get_collection()

    texts = [c["text"] for c in chunks]
    embeddings = embedder.encode(texts, show_progress_bar=False).tolist()

    collection.upsert(
        ids=[c["chunk_id"] for c in chunks],
        embeddings=embeddings,
        documents=texts,
        metadatas=[
            {"doc_title": c["doc_title"], "version": c["version"], "heading": c["heading"]} for c in chunks
        ],
    )

    global _bm25, _bm25_corpus_chunks
    _bm25 = None  # force rebuild in case docs changed
    _ensure_bm25_index()

    return len(chunks)


def dense_retrieve(query: str, k: int = 10) -> list[PolicyChunk]:
    embedder = _get_embedder()
    collection = _get_collection()
    query_embedding = embedder.encode([query]).tolist()

    results = collection.query(query_embeddings=query_embedding, n_results=k)

    chunks = []
    for i in range(len(results["ids"][0])):
        meta = results["metadatas"][0][i]
        chunks.append(
            PolicyChunk(
                chunk_id=results["ids"][0][i],
                text=results["documents"][0][i],
                doc_title=meta["doc_title"],
                version=meta["version"],
                score=1.0 - results["distances"][0][i],
                metadata=meta,
            )
        )
    return chunks


def sparse_retrieve(query: str, k: int = 10) -> list[PolicyChunk]:
    _ensure_bm25_index()
    assert _bm25 is not None  # set by _ensure_bm25_index()

    tokenized_query = query.lower().split()
    scores = _bm25.get_scores(tokenized_query)
    ranked_idx = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:k]

    chunks = []
    for i in ranked_idx:
        c = _bm25_corpus_chunks[i]
        chunks.append(
            PolicyChunk(
                chunk_id=c["chunk_id"],
                text=c["text"],
                doc_title=c["doc_title"],
                version=c["version"],
                score=float(scores[i]),
                metadata={"heading": c["heading"]},
            )
        )
    return chunks


def reciprocal_rank_fusion(
    dense_results: list[PolicyChunk], sparse_results: list[PolicyChunk], k: int = 60
) -> list[PolicyChunk]:
    fused_scores: dict[str, float] = {}
    chunk_lookup: dict[str, PolicyChunk] = {}

    for rank, chunk in enumerate(dense_results, start=1):
        fused_scores[chunk.chunk_id] = fused_scores.get(chunk.chunk_id, 0.0) + 1.0 / (k + rank)
        chunk_lookup[chunk.chunk_id] = chunk

    for rank, chunk in enumerate(sparse_results, start=1):
        fused_scores[chunk.chunk_id] = fused_scores.get(chunk.chunk_id, 0.0) + 1.0 / (k + rank)
        chunk_lookup.setdefault(chunk.chunk_id, chunk)

    ranked_ids = sorted(fused_scores, key=lambda cid: fused_scores[cid], reverse=True)
    fused = []
    for cid in ranked_ids:
        chunk = chunk_lookup[cid]
        chunk.score = fused_scores[cid]
        fused.append(chunk)
    return fused


def retrieve(query: str, top_k: int = 5) -> list[PolicyChunk]:
    dense = dense_retrieve(query)
    sparse = sparse_retrieve(query)
    fused = reciprocal_rank_fusion(dense, sparse)
    return fused[:top_k]
