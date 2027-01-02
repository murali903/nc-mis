"""Storage for Navya Procure: SQLite locally, or Postgres (Supabase) when MIS_DATABASE_URL is set.

The schema mirrors v2/db/0001_foundation.sql (companies, offices, sites, roles,
members, reporting line) plus the indent / purchase order / receipt tables. It is
plain SQL kept in one place so the same structure can be moved to Postgres later;
no rule lives here, only what can never be false (required fields, unique numbers).
"""
from __future__ import annotations

import contextlib
import os
import sqlite3
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_env_file() -> None:
    """Reads server/.env (KEY=VALUE lines) without overriding real environment variables."""
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env_file()
# When MIS_DATABASE_URL is set the app runs on Postgres (Supabase); otherwise on local SQLite.
DATABASE_URL = os.environ.get("MIS_DATABASE_URL", "").strip()
PG_SCHEMA = os.environ.get("MIS_PG_SCHEMA", "mis")
USE_PG = bool(DATABASE_URL)
# A Vercel preview (the dev branch) must never touch the data the team works in, even if it was given the same
# database settings as the live site.
PREVIEW = os.environ.get("VERCEL_ENV") == "preview"
if PREVIEW and PG_SCHEMA == "mis":
    PG_SCHEMA = "mis_dev"
# On Vercel the code folder is read-only and only /tmp can be written to.
SERVERLESS = bool(os.environ.get("VERCEL"))
# Supabase's session pooler (port 5432) allows only a handful of clients, and every idle serverless instance
# would hold one. On Vercel use the transaction pooler (port 6543), which shares connections between them.
if SERVERLESS and "pooler.supabase.com:5432" in DATABASE_URL and not os.environ.get("MIS_KEEP_SESSION_POOLER"):
    DATABASE_URL = DATABASE_URL.replace("pooler.supabase.com:5432", "pooler.supabase.com:6543")
DATA_DIR = Path(os.environ.get("MIS_DATA_DIR", "/tmp/mis" if SERVERLESS else ROOT / "data"))
DB_PATH = Path(os.environ.get("MIS_DB", DATA_DIR / "mis.db"))
UPLOAD_DIR = Path(os.environ.get("MIS_UPLOADS", DATA_DIR / "uploads"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
  id TEXT PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL, legal_name TEXT,
  gstin TEXT, pan TEXT, address TEXT, phone TEXT, email TEXT
);
CREATE TABLE IF NOT EXISTS offices (
  id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id),
  code TEXT NOT NULL, name TEXT NOT NULL, address TEXT, city TEXT, state TEXT, gstin TEXT,
  phone TEXT, active INTEGER NOT NULL DEFAULT 1, UNIQUE(company_id, code)
);
CREATE TABLE IF NOT EXISTS sites (
  id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id),
  office_id TEXT NOT NULL REFERENCES offices(id), code TEXT NOT NULL, name TEXT NOT NULL,
  location TEXT, budget REAL NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1, UNIQUE(company_id, code)
);
CREATE TABLE IF NOT EXISTS roles (
  id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id),
  key TEXT NOT NULL, name TEXT NOT NULL, permissions TEXT NOT NULL DEFAULT '[]',
  default_po_limit REAL, unlimited INTEGER NOT NULL DEFAULT 0, UNIQUE(company_id, key)
);
CREATE TABLE IF NOT EXISTS members (
  id TEXT PRIMARY KEY, company_id TEXT NOT NULL REFERENCES companies(id),
  name TEXT NOT NULL, email TEXT NOT NULL UNIQUE, phone TEXT, password_hash TEXT NOT NULL,
  role_key TEXT NOT NULL, reports_to TEXT REFERENCES members(id),
  po_limit REAL NOT NULL DEFAULT 0, po_unlimited INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT (datetime('now')),
  username TEXT, signup_pending INTEGER NOT NULL DEFAULT 0, must_change_password INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS member_sites (
  member_id TEXT NOT NULL REFERENCES members(id), site_id TEXT NOT NULL REFERENCES sites(id),
  PRIMARY KEY (member_id, site_id)
);
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY, member_id TEXT NOT NULL REFERENCES members(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS settings (
  company_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY (company_id, key)
);
CREATE TABLE IF NOT EXISTS vendors (
  id TEXT PRIMARY KEY, company_id TEXT NOT NULL, name TEXT NOT NULL, gstin TEXT, contact TEXT,
  phone TEXT, email TEXT, address TEXT, category TEXT, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS counters (key TEXT PRIMARY KEY, value INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS indents (
  id TEXT PRIMARY KEY, company_id TEXT NOT NULL, number TEXT UNIQUE,
  site_id TEXT NOT NULL REFERENCES sites(id), created_by TEXT NOT NULL REFERENCES members(id),
  status TEXT NOT NULL DEFAULT 'draft', priority TEXT NOT NULL DEFAULT 'normal',
  required_date TEXT, purpose TEXT, waiting_on TEXT, assigned_to TEXT,
  escalated_by TEXT NOT NULL DEFAULT '[]', involved TEXT NOT NULL DEFAULT '[]',
  last_remarks TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')),
  submitted_at TEXT, decided_at TEXT, completed_at TEXT, updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS indent_items (
  id TEXT PRIMARY KEY, indent_id TEXT NOT NULL REFERENCES indents(id) ON DELETE CASCADE,
  line_no INTEGER NOT NULL, description TEXT NOT NULL, unit TEXT NOT NULL, quantity REAL NOT NULL,
  remarks TEXT, dispatched REAL NOT NULL DEFAULT 0, dispatch_received REAL NOT NULL DEFAULT 0,
  received REAL NOT NULL DEFAULT 0, closed_short REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS pos (
  id TEXT PRIMARY KEY, company_id TEXT NOT NULL, number TEXT UNIQUE,
  indent_id TEXT REFERENCES indents(id), site_id TEXT NOT NULL REFERENCES sites(id),
  office_id TEXT NOT NULL REFERENCES offices(id), vendor_id TEXT REFERENCES vendors(id),
  created_by TEXT NOT NULL REFERENCES members(id), status TEXT NOT NULL DEFAULT 'draft',
  delivery_date TEXT, remarks TEXT, terms TEXT NOT NULL DEFAULT '{}', quotation_declaration TEXT,
  no_indent_reason TEXT, waiting_on TEXT, escalated_by TEXT NOT NULL DEFAULT '[]',
  involved TEXT NOT NULL DEFAULT '[]', total REAL NOT NULL DEFAULT 0, last_remarks TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')), issued_at TEXT, closed_at TEXT,
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS po_items (
  id TEXT PRIMARY KEY, po_id TEXT NOT NULL REFERENCES pos(id) ON DELETE CASCADE,
  indent_item_id TEXT REFERENCES indent_items(id), line_no INTEGER NOT NULL,
  description TEXT NOT NULL, unit TEXT NOT NULL, quantity REAL NOT NULL, rate REAL NOT NULL DEFAULT 0,
  gst_pct REAL NOT NULL DEFAULT 18, over_reason TEXT, received REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS grns (
  id TEXT PRIMARY KEY, company_id TEXT NOT NULL, number TEXT UNIQUE,
  po_id TEXT REFERENCES pos(id), indent_id TEXT REFERENCES indents(id),
  site_id TEXT NOT NULL REFERENCES sites(id), received_by TEXT NOT NULL REFERENCES members(id),
  remarks TEXT, challan_no TEXT, received_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS grn_items (
  id TEXT PRIMARY KEY, grn_id TEXT NOT NULL REFERENCES grns(id) ON DELETE CASCADE,
  po_item_id TEXT, indent_item_id TEXT, description TEXT NOT NULL, unit TEXT NOT NULL,
  quantity REAL NOT NULL, condition TEXT NOT NULL DEFAULT 'good', note TEXT
);
CREATE TABLE IF NOT EXISTS local_purchases (
  id TEXT PRIMARY KEY, company_id TEXT NOT NULL, number TEXT UNIQUE,
  site_id TEXT NOT NULL REFERENCES sites(id), recorded_by TEXT NOT NULL REFERENCES members(id),
  vendor_name TEXT NOT NULL, bill_no TEXT NOT NULL, bill_date TEXT NOT NULL, total REAL NOT NULL,
  reason TEXT, status TEXT NOT NULL DEFAULT 'pending_approval', waiting_on TEXT,
  decided_by TEXT, decision_remarks TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')),
  decided_at TEXT
);
CREATE TABLE IF NOT EXISTS local_purchase_items (
  id TEXT PRIMARY KEY, lp_id TEXT NOT NULL REFERENCES local_purchases(id) ON DELETE CASCADE,
  description TEXT NOT NULL, unit TEXT NOT NULL, quantity REAL NOT NULL, amount REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY, company_id TEXT NOT NULL, entity_type TEXT, entity_id TEXT,
  category TEXT NOT NULL DEFAULT 'other', filename TEXT NOT NULL, stored_name TEXT NOT NULL,
  mime TEXT, size INTEGER, uploaded_by TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS indent_bills (
  id TEXT PRIMARY KEY, company_id TEXT NOT NULL,
  indent_id TEXT NOT NULL REFERENCES indents(id) ON DELETE CASCADE,
  vendor_name TEXT NOT NULL, bill_no TEXT, bill_date TEXT NOT NULL, amount REAL NOT NULL,
  document_id TEXT, recorded_by TEXT NOT NULL REFERENCES members(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_indent_bills ON indent_bills(indent_id);
CREATE TABLE IF NOT EXISTS po_indents (
  po_id TEXT NOT NULL REFERENCES pos(id) ON DELETE CASCADE, indent_id TEXT NOT NULL REFERENCES indents(id),
  PRIMARY KEY (po_id, indent_id)
);
CREATE INDEX IF NOT EXISTS ix_po_indents ON po_indents(indent_id);
CREATE TABLE IF NOT EXISTS timeline (
  id INTEGER PRIMARY KEY AUTOINCREMENT, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL,
  at TEXT NOT NULL DEFAULT (datetime('now')), actor_id TEXT, action TEXT NOT NULL, remarks TEXT
);
CREATE TABLE IF NOT EXISTS comments (
  id INTEGER PRIMARY KEY AUTOINCREMENT, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL,
  author_id TEXT NOT NULL, body TEXT NOT NULL, at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_comments ON comments(entity_type, entity_id);
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT, member_id TEXT NOT NULL REFERENCES members(id),
  text TEXT NOT NULL, link TEXT, read INTEGER NOT NULL DEFAULT 0,
  at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, company_id TEXT, at TEXT NOT NULL DEFAULT (datetime('now')),
  type TEXT NOT NULL, entity_type TEXT, entity_id TEXT, actor_id TEXT, payload TEXT
);
CREATE INDEX IF NOT EXISTS ix_indents_site ON indents(site_id);
CREATE INDEX IF NOT EXISTS ix_indents_wait ON indents(waiting_on);
CREATE INDEX IF NOT EXISTS ix_pos_indent ON pos(indent_id);
CREATE INDEX IF NOT EXISTS ix_timeline ON timeline(entity_type, entity_id);
CREATE INDEX IF NOT EXISTS ix_notif ON notifications(member_id, read);
CREATE INDEX IF NOT EXISTS ix_docs ON documents(entity_type, entity_id);
"""


# ---------------------------------------------------------------- Postgres layer
import re

if USE_PG:
    import psycopg
    from psycopg_pool import ConnectionPool
    IntegrityError = (sqlite3.IntegrityError, psycopg.errors.IntegrityError)
else:
    IntegrityError = (sqlite3.IntegrityError,)

_POOL = None


class Row(tuple):
    """A result row readable by position (row[0]) and by column name (row["id"]), like sqlite3.Row."""
    def __new__(cls, names, values):
        o = super().__new__(cls, values)
        o._names = names
        return o

    def __getitem__(self, k):
        if isinstance(k, str):
            return super().__getitem__(self._names.index(k))
        return super().__getitem__(k)

    def keys(self):
        return list(self._names)


def _row_factory(cursor):
    names = [c.name for c in (cursor.description or [])]
    return lambda values: Row(names, values)


def _pg_sql(sql: str) -> str:
    sql = sql.replace("%", "%%").replace("?", "%s")
    m = re.match(r"\s*INSERT OR IGNORE INTO(.*)$", sql, re.S | re.I)
    if m:
        sql = "INSERT INTO" + m.group(1).rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
    return sql


class PgConn:
    """The small slice of the sqlite3 connection API the app uses, on top of a pooled psycopg connection."""
    def __init__(self, raw):
        self._c = raw

    def execute(self, sql, args=()):
        return self._c.execute(_pg_sql(sql), tuple(args))

    def close(self):
        if self._c is not None:
            _POOL.putconn(self._c)
            self._c = None


def _pg_schema_sql() -> list[str]:
    s = SCHEMA
    s = s.replace("datetime('now')", "to_char(now() at time zone 'utc', 'YYYY-MM-DD HH24:MI:SS')")
    s = s.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY")
    s = re.sub(r"\bREAL\b", "DOUBLE PRECISION", s)
    return [x.strip() for x in s.split(";") if x.strip()]


def _pool():
    global _POOL
    if _POOL is None:
        def configure(c):
            c.autocommit = True
            c.row_factory = _row_factory
            c.execute('SET search_path TO "%s"' % PG_SCHEMA)
        _POOL = ConnectionPool(DATABASE_URL, min_size=int(os.environ.get("MIS_PG_MIN", "1" if SERVERLESS else "6")), max_size=int(os.environ.get("MIS_PG_POOL", "10" if SERVERLESS else "12")), max_idle=(300 if SERVERLESS else 3600), kwargs={"connect_timeout": 15, "prepare_threshold": None, "options": "-c search_path=%s" % PG_SCHEMA}, configure=configure, open=True)
        try:
            _POOL.wait(timeout=20)
        except Exception:
            pass
    return _POOL


def pg_reset() -> None:
    """Drops and recreates the app schema (test data only)."""
    with psycopg.connect(DATABASE_URL, autocommit=True) as c:
        c.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % PG_SCHEMA)
        c.execute('CREATE SCHEMA "%s"' % PG_SCHEMA)


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def connect(path: Path | str | None = None):
    if USE_PG:
        return PgConn(_pool().getconn())
    p = Path(path) if path else DB_PATH
    if str(p) != ":memory:":
        p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), check_same_thread=False, isolation_level=None, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    if str(p) != ":memory:":
        conn.execute("PRAGMA journal_mode=WAL")
    return conn


MEMBER_COLUMNS = [("username", "TEXT"), ("signup_pending", "INTEGER NOT NULL DEFAULT 0"), ("must_change_password", "INTEGER NOT NULL DEFAULT 0")]


def _migrate(conn) -> None:
    """Brings a database created by an older build up to the current shape (idempotent)."""
    if USE_PG:
        for col, typ in MEMBER_COLUMNS:
            conn.execute("ALTER TABLE members ADD COLUMN IF NOT EXISTS %s %s" % (col, typ))
    else:
        have = {r[1] for r in conn.execute("PRAGMA table_info(members)").fetchall()}
        for col, typ in MEMBER_COLUMNS:
            if col not in have:
                conn.execute("ALTER TABLE members ADD COLUMN %s %s" % (col, typ))
    if USE_PG:
        conn.execute("ALTER TABLE indents ADD COLUMN IF NOT EXISTS dispatch_source TEXT")
        conn.execute("ALTER TABLE indents ADD COLUMN IF NOT EXISTS dispatch_expected TEXT")
    else:
        have_i = {r[1] for r in conn.execute("PRAGMA table_info(indents)").fetchall()}
        for col in ("dispatch_source", "dispatch_expected"):
            if col not in have_i:
                conn.execute("ALTER TABLE indents ADD COLUMN %s TEXT" % col)
    if USE_PG:
        conn.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS item_id TEXT")
    elif "item_id" not in {r[1] for r in conn.execute("PRAGMA table_info(documents)").fetchall()}:
        conn.execute("ALTER TABLE documents ADD COLUMN item_id TEXT")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_members_username ON members(lower(username))")
    conn.execute("CREATE TABLE IF NOT EXISTS data_version (id INTEGER PRIMARY KEY, v INTEGER NOT NULL)")
    conn.execute("INSERT INTO data_version(id, v) VALUES (1, 0) ON CONFLICT (id) DO NOTHING")
    for table, cols in LATER_COLUMNS.items():
        have = None if USE_PG else {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall()}
        for col, typ in cols:
            if USE_PG:
                conn.execute("ALTER TABLE %s ADD COLUMN IF NOT EXISTS %s %s" % (table, col, typ))
            elif col not in have:
                conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, typ))
    conn.execute("CREATE TABLE IF NOT EXISTS request_keys (key TEXT PRIMARY KEY, member_id TEXT NOT NULL, result TEXT, at TEXT NOT NULL)")


# Columns added after the first release, brought in on start (idempotent).
LATER_COLUMNS = {
    "pos": [("approved_by", "TEXT"), ("needs_reapproval", "INTEGER NOT NULL DEFAULT 0"), ("amend_count", "INTEGER NOT NULL DEFAULT 0")],
    "grns": [("reversed_at", "TEXT"), ("reversed_by", "TEXT"), ("reverse_reason", "TEXT")],
    "members": [("updated_at", "TEXT")],
    "offices": [("pincode", "TEXT"), ("email", "TEXT")],
    "local_purchases": [("escalated_by", "TEXT NOT NULL DEFAULT '[]'")],
    "roles": [("active", "INTEGER NOT NULL DEFAULT 1")],
    "indent_items": [("asked_quantity", "REAL"), ("line_note", "TEXT")],
    "indent_bills": [("lp_id", "TEXT")],
}


def init(conn) -> None:
    if USE_PG:
        conn.execute('CREATE SCHEMA IF NOT EXISTS "%s"' % PG_SCHEMA)
        for stmt in _pg_schema_sql():
            conn.execute(stmt)
        _migrate(conn)
        # The tables are only ever reached through this server. Row level security with no policy
        # keeps Supabase's public REST API (the publishable key) from reading or writing them.
        for r in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname=?", (PG_SCHEMA,)).fetchall():
            conn.execute('ALTER TABLE "%s"."%s" ENABLE ROW LEVEL SECURITY' % (PG_SCHEMA, r[0]))
        return
    conn.executescript(SCHEMA)
    _migrate(conn)


AFTER_WRITE: list = []  # called after every committed action (the app registers its cache clearing here)


@contextlib.contextmanager
def tx(conn):
    """One transaction per action: everything the action writes lands together or not at all."""
    conn.execute("BEGIN")
    if USE_PG:
        conn.execute("SELECT pg_advisory_xact_lock(7001)")  # one writer at a time, as with SQLite's BEGIN IMMEDIATE
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        # every server instance compares this number before answering from memory (see version())
        conn.execute("UPDATE data_version SET v=v+1 WHERE id=1")
        conn.execute("COMMIT")
        for fn in AFTER_WRITE:
            fn()


def version(conn) -> int:
    """A number that goes up with every committed change, shared by all server instances through the database."""
    r = conn.execute("SELECT v FROM data_version WHERE id=1").fetchone()
    return r[0] if r else -1


def rows(conn, sql: str, args=()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def row(conn, sql: str, args=()) -> dict | None:
    r = conn.execute(sql, args).fetchone()
    return dict(r) if r else None
