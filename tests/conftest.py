import pytest

from agents import adk_tools
from erp import mock_erp
from review import review_queue
from risk import duplicate_check


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    """Every test gets empty, temporary data files, so tests never read or write the
    real ledger, review queue or ERP store under data/."""
    monkeypatch.setattr(duplicate_check, "PROCESSED_INVOICES_PATH", tmp_path / "processed.json")
    monkeypatch.setattr(review_queue, "REVIEW_TASKS_PATH", tmp_path / "review_tasks.json")
    monkeypatch.setattr(mock_erp, "POSTED_INVOICES_PATH", tmp_path / "erp_posted.json")

    uploads = tmp_path / "uploads"
    uploads.mkdir()
    monkeypatch.setattr(adk_tools, "ALLOWED_IMAGE_DIRS", [uploads])
    adk_tools._EXTRACTION_CACHE.clear()
    return tmp_path


@pytest.fixture
def invoice_image(isolated_data):
    """A real file inside the allowed upload folder, for tools that check the path."""
    path = isolated_data / "uploads" / "invoice.png"
    path.write_bytes(b"fake image bytes")
    return str(path)
