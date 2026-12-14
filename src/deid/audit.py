"""Tamper-evident audit log of release decisions: each row carries the hash of the previous one.

Editing or deleting any past row breaks every later hash, which ``verify`` reports with the first bad
sequence number. Keep the latest hash somewhere the database admins cannot write (e.g. the release
manifest, which is signed) and the log is also protected against truncation.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

import duckdb

# ``recorded_at`` and ``detail`` are stored as the exact text that was hashed: re-rendering a timestamp or JSON
# on read must never be able to change a hash.
DDL = """CREATE TABLE IF NOT EXISTS audit_log (
    seq BIGINT PRIMARY KEY, recorded_at VARCHAR, actor VARCHAR, action VARCHAR, study_id VARCHAR, detail VARCHAR,
    prev_hash VARCHAR, hash VARCHAR)"""
GENESIS = "0" * 64


def _hash(prev: str, seq: int, at: str, actor: str, action: str, study: str | None, detail: str) -> str:
    body = json.dumps([prev, seq, at, actor, action, study, detail], separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def append(con: duckdb.DuckDBPyConnection, actor: str, action: str, study_id: str | None, detail: dict) -> str:
    con.execute(DDL)
    last = con.execute("SELECT seq, hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
    seq, prev = (last[0] + 1, last[1]) if last else (1, GENESIS)
    at = datetime.now(UTC).isoformat()
    body = json.dumps(detail, sort_keys=True, default=str)
    h = _hash(prev, seq, at, actor, action, study_id, body)
    con.execute("INSERT INTO audit_log VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [seq, at, actor, action, study_id, body, prev, h])
    return h


def verify(con: duckdb.DuckDBPyConnection) -> tuple[bool, int | None]:
    """(ok, first broken seq). Read-only: an absent log is an empty, intact one."""
    if not con.execute("SELECT 1 FROM duckdb_tables() WHERE table_name = 'audit_log'").fetchone():
        return True, None
    prev = GENESIS
    expected_seq = 1
    for seq, at, actor, action, study, detail, prev_hash, h in con.execute(
            "SELECT seq, recorded_at, actor, action, study_id, detail, prev_hash, hash FROM audit_log ORDER BY seq").fetchall():
        if seq != expected_seq or prev_hash != prev or _hash(prev, seq, at, actor, action, study, detail) != h:
            return False, seq
        prev, expected_seq = h, seq + 1
    return True, None
