import os

from dotenv import load_dotenv
from google import genai

from settings import gemini_model_id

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
        _client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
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
    retrieved = retrieve(question, top_k=5)
    reranked = rerank(question, retrieved, top_k=3)

    relevant = [c for c in reranked if c.score >= RELEVANCE_SCORE_THRESHOLD]
    if not relevant:
        return CitedAnswer(answer="No policy found for this question.", citations=[])

    context = _build_context(relevant)
    prompt = ANSWER_PROMPT_TEMPLATE.format(context=context, question=question)

    client = _get_client()
    response = client.models.generate_content(
        model=gemini_model_id(),
        contents=[prompt],
    )
    answer_text = response.text.strip()

    if "no policy found" in answer_text.lower():
        return CitedAnswer(answer="No policy found for this question.", citations=[])

    citations = [
        {"doc_title": c.doc_title, "version": c.version, "heading": c.metadata.get("heading", "")}
        for c in relevant
    ]
    return CitedAnswer(answer=answer_text, citations=citations)
