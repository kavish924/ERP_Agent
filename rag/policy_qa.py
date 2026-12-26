import os

from dotenv import load_dotenv
from google import genai
from google.genai import types

from observability.tracing import record_gemini_usage, tracer
from settings import gemini_model_id, gemini_retry_options

from .reranker import rerank
from .retriever import retrieve

load_dotenv()

RELEVANCE_SCORE_THRESHOLD = -5.0

ANSWER_PROMPT_TEMPLATE = """You are an AP policy assistant. Answer the question using ONLY the \
policy excerpts below. Do not use any outside knowledge. If the excerpts do not contain enough \
information to answer, respond with exactly: "No policy found for this question."

Policy excerpts:
{context}

Question: {question}

Answer in 2-3 sentences, grounded strictly in the excerpts above.
"""

_client = None


def _get_client():
    global _client
    if _client is None:
        _client = genai.Client(
            api_key=os.environ["GOOGLE_API_KEY"],
            http_options=types.HttpOptions(retry_options=gemini_retry_options()),
        )
    return _client


class CitedAnswer:
    def __init__(self, answer: str, citations: list[dict]):
        self.answer = answer
        self.citations = citations

    def __repr__(self):
        cite_str = "; ".join(f"{c['doc_title']} ({c['heading']})" for c in self.citations)
        return f"CitedAnswer(answer={self.answer!r}, citations=[{cite_str}])"


def _build_context(chunks: list) -> str:
    parts = []
    for i, c in enumerate(chunks, start=1):
        heading = c.metadata.get("heading", "")
        parts.append(f"[{i}] {c.doc_title} — {heading}\n{c.text}")
    return "\n\n".join(parts)


def answer_policy_question(question: str) -> CitedAnswer:
    with tracer.start_as_current_span("rag.retrieve") as span:
        retrieved = retrieve(question, top_k=5)
        span.set_attribute("rag.candidates", len(retrieved))
    with tracer.start_as_current_span("rag.rerank") as span:
        reranked = rerank(question, retrieved, top_k=3)
        span.set_attribute("rag.top_score", max((c.score for c in reranked), default=0.0))

    relevant = [c for c in reranked if c.score >= RELEVANCE_SCORE_THRESHOLD]
    if not relevant:
        return CitedAnswer(answer="No policy found for this question.", citations=[])

    context = _build_context(relevant)
    prompt = ANSWER_PROMPT_TEMPLATE.format(context=context, question=question)

    client = _get_client()
    model = gemini_model_id()
    with tracer.start_as_current_span("gemini.policy_answer", attributes={"rag.chunks": len(relevant)}):
        response = client.models.generate_content(model=model, contents=[prompt])
        record_gemini_usage(response, model)
    answer_text = response.text.strip()

    if "no policy found" in answer_text.lower():
        return CitedAnswer(answer="No policy found for this question.", citations=[])

    citations = [
        {"doc_title": c.doc_title, "version": c.version, "heading": c.metadata.get("heading", "")}
        for c in relevant
    ]
    return CitedAnswer(answer=answer_text, citations=citations)
