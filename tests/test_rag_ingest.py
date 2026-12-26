from rag.ingest import chunk_document, load_policy_documents


def test_loads_all_policy_docs():
    docs = load_policy_documents()
    assert len(docs) == 3
    titles = {d["title"] for d in docs}
    assert "Invoice Approval Thresholds Policy" in titles


def test_frontmatter_parsed_correctly():
    docs = load_policy_documents()
    approval_doc = next(d for d in docs if "Approval Thresholds" in d["title"])
    assert approval_doc["version"] == "1.0"
    assert approval_doc["effective_date"] == "2026-01-01"


def test_chunking_splits_on_headings():
    docs = load_policy_documents()
    approval_doc = next(d for d in docs if "Approval Thresholds" in d["title"])
    chunks = chunk_document(approval_doc)
    assert len(chunks) == 3
    headings = {c["heading"] for c in chunks}
    assert "No-PO Invoice Handling" in headings
    for c in chunks:
        assert c["doc_title"] == approval_doc["title"]
        assert c["version"] == "1.0"
