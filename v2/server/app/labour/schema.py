"""The module's database structure: is it there, and how to put it there for local runs and tests.

The structure itself is the numbered SQL files in v2/db/migrations/labour (see the design
document, section 7). On a real database those files are run by hand, never by the application.
This file only:

  * tells the rest of the module whether its tables exist (`installed`), and
  * applies the same files to a local SQLite database or a throwaway test schema (`apply`,
    `rollback`), so development and the automated tests use the real structure.

The files are written for Postgres. SQLite needs three small adjustments, made in `_for_sqlite`:
blocks marked `-- pg-only:begin` / `-- pg-only:end` are skipped, and `IF [NOT] EXISTS` is
removed from `ALTER TABLE ... ADD/DROP COLUMN`, which SQLite does not accept (the column is
checked for here instead).
"""
from __future__ import annotations

import re
from pathlib import Path

from .. import db

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "db" / "migrations" / "labour"
_PG_ONLY = re.compile(r"^-- pg-only:begin\s*$(.*?)^-- pg-only:end\s*$", re.S | re.M)
_ADD_COLUMN = re.compile(r"ALTER TABLE (\w+) ADD COLUMN IF NOT EXISTS (\w+)", re.I)
_DROP_COLUMN = re.compile(r"ALTER TABLE (\w+) DROP COLUMN IF EXISTS (\w+)", re.I)


def migration_files() -> list[Path]:
    """The forward scripts, in the order they must be run."""
    return sorted(p for p in MIGRATIONS_DIR.glob("[0-9]*.sql") if not p.name.endswith(".rollback.sql"))


def rollback_files() -> list[Path]:
    """The rollback scripts, newest first: the order they must be run in."""
    return sorted(MIGRATIONS_DIR.glob("[0-9]*.rollback.sql"), reverse=True)


_SEEN: set = set()          # databases already found to have the tables (they do not go away while the app runs)


def _where() -> str:
    return "pg:" + db.PG_SCHEMA if db.USE_PG else "sqlite:" + str(db.DB_PATH)


def installed(conn) -> bool:
    """True when the labour tables exist on this database. Until then the module stays switched off.

    Asks the catalogue instead of trying the table: on Postgres a failed statement would spoil the
    caller's open transaction."""
    key = _where()
    if key in _SEEN:
        return True
    if db.USE_PG:
        found = conn.execute("SELECT to_regclass('lb_schema_migrations') IS NOT NULL").fetchone()[0]
    else:
        found = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lb_schema_migrations'").fetchone() is not None
    if found:
        _SEEN.add(key)
    return bool(found)


def forget() -> None:
    """Drops what `installed` remembers. For tests that roll the structure back."""
    _SEEN.clear()


def applied_versions(conn) -> list[int]:
    if not installed(conn):
        return []
    return [r["version"] for r in db.rows(conn, "SELECT version FROM lb_schema_migrations ORDER BY version")]


def apply(conn) -> None:
    """Runs every forward script. For local SQLite and test schemas only: never call this on live data."""
    for f in migration_files():
        _run(conn, f.read_text(encoding="utf8"))


def rollback(conn) -> None:
    """Runs every rollback script, newest first. For local SQLite and test schemas only."""
    for f in rollback_files():
        _run(conn, f.read_text(encoding="utf8"))
    forget()


def _strip_comments(sql: str) -> str:
    return "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))


def _columns(conn, table: str) -> set[str]:
    return {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table).fetchall()}


def _for_sqlite(conn, statement: str) -> str | None:
    """The statement as SQLite accepts it, or None when there is nothing to do."""
    m = _ADD_COLUMN.match(statement)
    if m:
        if m.group(2) in _columns(conn, m.group(1)):
            return None
        return statement.replace(" IF NOT EXISTS", "", 1)
    m = _DROP_COLUMN.match(statement)
    if m:
        if m.group(2) not in _columns(conn, m.group(1)):
            return None
        return statement.replace(" IF EXISTS", "", 1)
    return statement


def _run(conn, sql: str) -> None:
    if db.USE_PG:
        # Each pg-only block is one statement (a DO block holds semicolons of its own).
        parts: list[str] = []
        pos = 0
        for m in _PG_ONLY.finditer(sql):
            parts += _split(sql[pos:m.start()])
            block = _strip_comments(m.group(1)).strip()
            parts += [block] if block.upper().startswith("DO ") else _split(block)
            pos = m.end()
        parts += _split(sql[pos:])
        for statement in parts:
            conn.execute(statement)
        return
    for statement in _split(_PG_ONLY.sub("", sql)):
        statement = _for_sqlite(conn, statement)
        if statement:
            conn.execute(statement)


def _split(sql: str) -> list[str]:
    return [s.strip() for s in _strip_comments(sql).split(";") if s.strip()]
