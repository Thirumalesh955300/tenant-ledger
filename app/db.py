import os
import sqlite3
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS firms(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, tz TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS api_keys(
  key_hash TEXT PRIMARY KEY, firm_id INTEGER NOT NULL REFERENCES firms(id),
  actor TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('read','write','support')));
CREATE TABLE IF NOT EXISTS transactions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  firm_id INTEGER NOT NULL REFERENCES firms(id),
  external_id TEXT,                      -- NULL only for reversals
  type TEXT NOT NULL,
  client_ref TEXT NOT NULL,
  to_client_ref TEXT,
  currency TEXT NOT NULL,
  amount INTEGER NOT NULL CHECK(amount > 0),
  effective_date TEXT NOT NULL,
  reverses_id INTEGER REFERENCES transactions(id),
  flags TEXT NOT NULL,
  created_at TEXT NOT NULL,
  created_by TEXT NOT NULL,
  UNIQUE(firm_id, external_id),          -- re-sent rows cannot double count
  UNIQUE(firm_id, reverses_id));         -- a transaction is reversed at most once
CREATE INDEX IF NOT EXISTS ix_txn_similar
  ON transactions(firm_id, client_ref, effective_date, amount);
-- One signed entry per affected client. Balances are always derived from these.
CREATE TABLE IF NOT EXISTS entries(
  id INTEGER PRIMARY KEY,
  firm_id INTEGER NOT NULL,
  txn_id INTEGER NOT NULL REFERENCES transactions(id),
  client_ref TEXT NOT NULL,
  category TEXT NOT NULL,
  currency TEXT NOT NULL,
  delta INTEGER NOT NULL,
  effective_date TEXT NOT NULL,
  created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_entries
  ON entries(firm_id, client_ref, currency, effective_date);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY, firm_id INTEGER NOT NULL, at TEXT NOT NULL,
  actor TEXT NOT NULL, action TEXT NOT NULL, subject TEXT NOT NULL, detail TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_audit ON audit_log(firm_id, id);
"""

# History is append-only, enforced by the database and not only by the application.
for _table in ("transactions", "entries", "audit_log"):
    for _op in ("UPDATE", "DELETE"):
        SCHEMA += f"""
CREATE TRIGGER IF NOT EXISTS {_table}_no_{_op.lower()} BEFORE {_op} ON {_table}
BEGIN SELECT RAISE(ABORT, 'history is append-only'); END;"""


def path() -> str:
    return os.environ.get("LEDGER_DB", "ledger.db")


@contextmanager
def connect(write: bool = False):
    """One connection and one transaction per unit of work.

    Writers take the write lock up front (BEGIN IMMEDIATE), so a check followed by
    an insert cannot interleave with another writer.
    """
    conn = sqlite3.connect(path(), timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.execute("COMMIT")
    finally:
        conn.close()  # closing an uncommitted transaction rolls it back


def init() -> None:
    conn = sqlite3.connect(path())
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
    finally:
        conn.close()
