import pytest

import rate_limit
from agents import adk_tools
from storage import db


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    """Every test gets an empty, temporary database, so tests never read or write the
    real ledger, review queue or ERP store in data/app.db."""
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "app.db")

    uploads = tmp_path / "uploads"
    uploads.mkdir()
    monkeypatch.setattr(adk_tools, "ALLOWED_IMAGE_DIRS", [uploads])
    adk_tools._EXTRACTION_CACHE.clear()
    rate_limit.limiter.reset()
    return tmp_path


@pytest.fixture
def invoice_image(isolated_data):
    """A real file inside the allowed upload folder, for tools that check the path."""
    path = isolated_data / "uploads" / "invoice.png"
    path.write_bytes(b"fake image bytes")
    return str(path)
