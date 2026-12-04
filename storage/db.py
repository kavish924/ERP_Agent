"""
One SQLite database for everything the app has to remember: review tasks, the
duplicate ledger and the mock ERP's postings.

Why SQLite rather than the JSON files it replaces:
- Each operation touches only the rows it needs instead of rewriting a whole file.
- Unique constraints make the database itself refuse a second ERP posting or a second
  ledger entry for the same invoice, whatever the application code does.
- A write transaction (BEGIN IMMEDIATE) takes SQLite's database-wide write lock, which
  holds across processes. "Check for a duplicate -> post -> record" inside one
  transaction can't interleave with another uvicorn worker doing the same, which the
  old in-process threading lock couldn't promise.

The path comes from APP_DB_PATH (default data/app.db). Tests and the eval harness point
DB_PATH at a temporary file.
"""
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

DB_PATH = Path(os.environ.get("APP_DB_PATH") or Path(__file__).resolve().parent.parent / "data" / "app.db")

# How long a writer waits for another process's transaction before giving up.
BUSY_TIMEOUT_SECONDS = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS review_tasks (
    task_id        TEXT PRIMARY KEY,
    vendor_name    TEXT NOT NULL,
    invoice_number TEXT NOT NULL,
    po_number      TEXT,
    grand_total    REAL NOT NULL,
    reason         TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending', 'approved', 'rejected')),
    invoice_json   TEXT,
    reviewed_by    TEXT,
    reviewed_at    TEXT,
    erp_id         TEXT,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS review_tasks_status ON review_tasks (status, created_at);

-- The duplicate ledger. Totals are stored in cents so equality is exact.
CREATE TABLE IF NOT EXISTS processed_invoices (
    vendor_key           TEXT NOT NULL,
    invoice_key          TEXT NOT NULL,
    total_cents          INTEGER NOT NULL,
    source_document_hash TEXT,
    recorded_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (vendor_key, invoice_key, total_cents)
);

-- The mock ERP. One row per idempotency key, ever.
CREATE TABLE IF NOT EXISTS erp_postings (
    seq             INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT NOT NULL UNIQUE,
    erp_id          TEXT NOT NULL UNIQUE,
    invoice_json    TEXT NOT NULL,
    posted_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
"""

_local = threading.local()
_initialised: set[str] = set()
_init_lock = threading.Lock()


def _connect() -> sqlite3.Connection:
    path = Path(DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: we issue BEGIN/COMMIT ourselves, so the transaction
    # boundaries are exactly the `with transaction()` blocks.
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    key = str(path)
    if key not in _initialised:
        with _init_lock:
            if key not in _initialised:
                # WAL lets readers keep reading while one writer holds the lock.
                conn.execute("PRAGMA journal_mode = WAL")
                conn.executescript(SCHEMA)
                _initialised.add(key)
    return conn


@contextmanager
def transaction(write: bool = True) -> Iterator[sqlite3.Connection]:
    """Run a block in one transaction; commit on success, roll back on any error.

    A write transaction takes the database's write lock up front (BEGIN IMMEDIATE), so
    it also serialises against other processes. A nested `transaction()` in the same
    thread joins the outer one instead of opening a second connection, which would
    otherwise wait on the outer block's lock forever."""
    outer = getattr(_local, "conn", None)
    if outer is not None:
        yield outer
        return

    conn = _connect()
    _local.conn = conn
    try:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    finally:
        _local.conn = None
        conn.close()
