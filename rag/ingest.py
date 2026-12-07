import re
from pathlib import Path

POLICY_DIR = Path(__file__).parent.parent / "data" / "policies"

FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n(.*)$", re.DOTALL)


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    match = FRONTMATTER_RE.match(text)
    if not match:
        return {}, text
    raw_meta, body = match.groups()
    meta = {}
    for line in raw_meta.splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip().strip('"')
    return meta, body


def load_policy_documents() -> list[dict]:
    docs = []
    for path in sorted(POLICY_DIR.glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        meta, body = _parse_frontmatter(raw)
        docs.append(
            {
                "id": path.stem,
                "title": meta.get("title", path.stem),
                "version": meta.get("version", "1.0"),
                "effective_date": meta.get("effective_date", ""),
                "content": body.strip(),
            }
        )
    return docs


def chunk_document(doc: dict) -> list[dict]:
    sections = re.split(r"\n(?=## )", doc["content"])
    chunks = []
    for i, section in enumerate(sections):
        section = section.strip()
        if not section:
            continue
        heading_match = re.match(r"^##\s+(.+)", section)
        heading = heading_match.group(1).strip() if heading_match else doc["title"]
        chunks.append(
            {
                "chunk_id": f"{doc['id']}::{i}",
                "text": section,
                "doc_id": doc["id"],
                "doc_title": doc["title"],
                "version": doc["version"],
                "effective_date": doc["effective_date"],
                "heading": heading,
            }
        )
    return chunks


def ingest_all() -> list[dict]:
    all_chunks = []
    for doc in load_policy_documents():
        all_chunks.extend(chunk_document(doc))
    return all_chunks


if __name__ == "__main__":
    chunks = ingest_all()
    print(f"Loaded {len(chunks)} chunks from {POLICY_DIR}")
    for c in chunks:
        print(f"  - [{c['doc_title']}] {c['heading']} ({len(c['text'])} chars)")
