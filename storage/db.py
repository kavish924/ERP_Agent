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

import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from storage.money import to_cents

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
    -- approval_id (the signed approval that authorised the write) is added by _migrate.
);

-- Signed approvals (erp/approvals.py): the only thing the ERP gateway accepts as
-- authorisation for a write. One row per approval issued, whether or not it was used.
CREATE TABLE IF NOT EXISTS approvals (
    approval_id     TEXT PRIMARY KEY,
    invoice_hash    TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    decision        TEXT NOT NULL CHECK (decision IN ('auto_post', 'human_approval')),
    approver        TEXT NOT NULL,
    issued_at       TEXT NOT NULL,
    signature       TEXT NOT NULL
);

-- Observability (observability/decisions.py). Append-only: the code only inserts.
-- One row per invoice run: where it went and what it cost.
CREATE TABLE IF NOT EXISTS decisions (
    seq            INTEGER PRIMARY KEY AUTOINCREMENT,
    correlation_id TEXT NOT NULL,
    trace_id       TEXT,
    outcome        TEXT NOT NULL
                   CHECK (outcome IN ('auto_posted', 'escalated', 'refused', 'unrouted', 'error')),
    risk_level     TEXT,
    vendor         TEXT,
    invoice_number TEXT,
    grand_total    REAL,
    seconds        REAL NOT NULL,
    gemini_calls   INTEGER NOT NULL,
    input_tokens   INTEGER NOT NULL,
    output_tokens  INTEGER NOT NULL,
    model          TEXT,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS decisions_created ON decisions (created_at);

-- Every refusal by a guardrail and every review decision, with its reason.
CREATE TABLE IF NOT EXISTS audit_events (
    seq            INTEGER PRIMARY KEY AUTOINCREMENT,
    correlation_id TEXT,
    trace_id       TEXT,
    stage          TEXT NOT NULL,
    event          TEXT NOT NULL,
    reason         TEXT,
    detail_json    TEXT,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS audit_events_created ON audit_events (created_at);

-- Messages the agent drafted to ask a vendor for something missing (agents/adk_tools.py,
-- request_vendor_clarification). Drafts only: nothing in the app sends them; a reviewer
-- sees them next to the review task for the same document.
CREATE TABLE IF NOT EXISTS vendor_clarifications (
    draft_id       TEXT PRIMARY KEY,
    correlation_id TEXT,
    document_hash  TEXT NOT NULL,
    vendor_name    TEXT NOT NULL,
    invoice_number TEXT NOT NULL,
    missing_json   TEXT NOT NULL,
    subject        TEXT NOT NULL,
    body           TEXT NOT NULL,
    agent_note     TEXT,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS vendor_clarifications_doc ON vendor_clarifications (document_hash);
"""

# Records that must never change once written. The database refuses UPDATE and DELETE on
# them, so a bug or a compromised code path can't quietly rewrite history.
APPEND_ONLY_TABLES = ("approvals", "audit_events", "decisions", "erp_postings", "vendor_clarifications")

APPEND_ONLY_TRIGGERS = "".join(
    f"""
CREATE TRIGGER IF NOT EXISTS {table}_no_update BEFORE UPDATE ON {table}
BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END;
CREATE TRIGGER IF NOT EXISTS {table}_no_delete BEFORE DELETE ON {table}
BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END;
"""
    for table in APPEND_ONLY_TABLES
)

log = logging.getLogger(__name__)

_local = threading.local()
_initialised: set[str] = set()
_init_lock = threading.Lock()


def _connect() -> sqlite3.Connection:
    path = Path(DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    # A missing file means a new, empty database (first run, or someone deleted it while
    # the server was running): it needs its tables even if this path was set up before.
    fresh = not path.exists()
    # isolation_level=None: we issue BEGIN/COMMIT ourselves, so the transaction
    # boundaries are exactly the `with transaction()` blocks.
    conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    key = str(path)
    if fresh or key not in _initialised:
        with _init_lock:
            if fresh or key not in _initialised:
                _create_schema(conn)
                _import_legacy_json(conn, Path(os.environ.get("LEGACY_DATA_DIR") or path.parent))
                _initialised.add(key)
    return conn


def _create_schema(conn: sqlite3.Connection) -> None:
    """Switch to WAL and create the tables, once per database file.

    _init_lock only covers threads in this process. When several server processes open a
    fresh database at the same moment, SQLite can refuse the journal-mode switch with an
    immediate "database is locked" instead of waiting out the busy timeout, so retry
    briefly. WAL is stored in the file, so after the first process sets it the others
    skip the switch entirely."""
    deadline = time.monotonic() + BUSY_TIMEOUT_SECONDS
    while True:
        try:
            # WAL lets readers keep reading while one writer holds the lock.
            if conn.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
                conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
            _migrate(conn)
            conn.executescript(APPEND_ONLY_TRIGGERS)
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


def _migrate(conn: sqlite3.Connection) -> None:
    """Columns added after a table first shipped. CREATE TABLE IF NOT EXISTS leaves an
    existing table as it was, so they're added here."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(erp_postings)")}
    if "approval_id" not in columns:
        try:
            conn.execute("ALTER TABLE erp_postings ADD COLUMN approval_id TEXT")
        except sqlite3.OperationalError as exc:  # another process added it first
            if "duplicate column" not in str(exc):
                raise
    # Which mode handled each run (agent or fixed pipeline), and whether a budget stopped it.
    decision_columns = {row[1] for row in conn.execute("PRAGMA table_info(decisions)")}
    for column, ddl in (("mode", "TEXT"), ("budget_stop", "TEXT"), ("tool_calls", "INTEGER")):
        if column not in decision_columns:
            try:
                conn.execute(f"ALTER TABLE decisions ADD COLUMN {column} {ddl}")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc):
                    raise
    # One posting per approval: an approval can't authorise two writes.
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS erp_postings_approval ON erp_postings (approval_id)")


# --- one-time import of the JSON files this database replaced -----------------------
# Before SQLite, state lived in data/review_tasks.json, data/processed_invoices.json and
# data/erp_posted_invoices.json. Without importing them, an upgrade would forget which
# invoices were already posted (so they could be posted again) and every pending review.
# Each file is imported once, into an empty table, then renamed to *.json.imported.

LEGACY_FILES = ("review_tasks.json", "processed_invoices.json", "erp_posted_invoices.json")


def _import_legacy_json(conn: sqlite3.Connection, legacy_dir: Path) -> None:
    sources = {name: legacy_dir / name for name in LEGACY_FILES if (legacy_dir / name).is_file()}
    if not sources:
        return

    conn.execute("BEGIN IMMEDIATE")
    try:
        if "review_tasks.json" in sources and _is_empty(conn, "review_tasks"):
            for t in json.loads(sources["review_tasks.json"].read_text()):
                conn.execute(
                    "INSERT OR IGNORE INTO review_tasks (task_id, vendor_name, invoice_number, po_number, "
                    "grand_total, reason, status, invoice_json, reviewed_by, reviewed_at, erp_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        t["task_id"],
                        t["vendor_name"],
                        t["invoice_number"],
                        t.get("po_number"),
                        t["grand_total"],
                        t["reason"],
                        t.get("status", "pending"),
                        json.dumps(t["invoice"]) if t.get("invoice") else None,
                        t.get("reviewed_by"),
                        t.get("reviewed_at"),
                        t.get("erp_id"),
                    ),
                )
        if "processed_invoices.json" in sources and _is_empty(conn, "processed_invoices"):
            for r in json.loads(sources["processed_invoices.json"].read_text()):
                # The old ledger stored keys already normalised, with the total rounded to 2 dp.
                conn.execute(
                    "INSERT OR IGNORE INTO processed_invoices (vendor_key, invoice_key, total_cents, "
                    "source_document_hash) VALUES (?, ?, ?, ?)",
                    (
                        r["vendor_name"],
                        r["invoice_number"],
                        to_cents(float(r["grand_total"])),
                        r.get("source_document_hash"),
                    ),
                )
        if "erp_posted_invoices.json" in sources and _is_empty(conn, "erp_postings"):
            for idempotency_key, record in json.loads(
                sources["erp_posted_invoices.json"].read_text()
            ).items():
                record = dict(record)
                erp_id = record.pop("erp_id")
                conn.execute(
                    "INSERT OR IGNORE INTO erp_postings (seq, idempotency_key, erp_id, invoice_json) "
                    "VALUES (?, ?, ?, ?)",
                    (int(erp_id.rsplit("-", 1)[-1]), idempotency_key, erp_id, json.dumps(record)),
                )
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")

    for source in sources.values():
        source.replace(source.with_name(source.name + ".imported"))
        log.warning(
            "Imported %s into %s; the original is kept as %s.imported", source.name, DB_PATH, source.name
        )


def _is_empty(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is None


@contextmanager
def transaction(write: bool = True) -> Iterator[sqlite3.Connection]:
    """Run a block in one transaction; commit on success, roll back on any error.

    A write transaction takes the database's write lock up front (BEGIN IMMEDIATE), so
    it also serialises against other processes. A nested `transaction()` in the same
    thread joins the outer one instead of opening a second connection, which would
    otherwise wait on the outer block's lock forever.

    A write can't join a read-only outer transaction: that one started with a plain
    BEGIN, and upgrading it to a writer fails at once with "database is locked" whenever
    another process wrote in between, instead of waiting out the busy timeout. Open the
    outer block with write=True instead."""
    outer = getattr(_local, "conn", None)
    if outer is not None:
        if write and not getattr(_local, "write", False):
            raise RuntimeError("A write transaction can't be nested inside a read-only one")
        yield outer
        return

    conn = _connect()
    _local.conn = conn
    _local.write = write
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
        _local.write = False
        conn.close()
