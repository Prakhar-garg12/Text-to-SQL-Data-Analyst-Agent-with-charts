"""Safe execution of read-only SQL against SQLite (layers 2 and 3)."""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from . import config
from .guardrails import GuardrailViolation, validate_sql

# sqlite authorizer action codes (numeric so it works on every Python version)
_SQLITE_OK, _SQLITE_DENY = 0, 1
_READ, _SELECT, _FUNCTION, _RECURSIVE = 20, 21, 31, 33
_BLOCKED_FUNCS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"}


class QueryTimeout(Exception):
    pass


class QueryError(Exception):
    """SQL was allowed but failed at execution (bad column, syntax...). Repairable."""


@dataclass
class QueryResult:
    sql: str
    columns: list
    rows: list
    truncated: bool
    duration_ms: int


def _authorizer(action, arg1, arg2, dbname, source):
    if action in (_SELECT, _RECURSIVE):
        return _SQLITE_OK
    if action == _READ:
        if arg1 and str(arg1).lower().startswith("sqlite_"):
            return _SQLITE_DENY
        return _SQLITE_OK
    if action == _FUNCTION:
        return _SQLITE_DENY if str(arg2).lower() in _BLOCKED_FUNCS else _SQLITE_OK
    return _SQLITE_DENY  # everything else: INSERT/UPDATE/DELETE/CREATE/DROP/PRAGMA/ATTACH...


def connect_readonly(db_path: Path | None = None) -> sqlite3.Connection:
    path = Path(db_path or config.DB_PATH).resolve()
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, check_same_thread=False)
    conn.set_authorizer(_authorizer)
    return conn


def execute_readonly(sql: str, db_path: Path | None = None, max_rows: int | None = None,
                     timeout_s: float | None = None) -> QueryResult:
    """Validate then run `sql` with all three safety layers. Never raises raw sqlite errors."""
    max_rows = max_rows or config.MAX_ROWS
    timeout_s = timeout_s or config.QUERY_TIMEOUT_S
    sql = validate_sql(sql)                      # layer 1 (raises GuardrailViolation)
    conn = connect_readonly(db_path)             # layer 2 (read-only file handle)
    started = time.monotonic()
    deadline = started + timeout_s

    def _progress():                              # layer 3 (wall-clock timeout)
        return 1 if time.monotonic() > deadline else 0

    conn.set_progress_handler(_progress, 1000)
    try:
        cur = conn.execute(sql)
        columns = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchmany(max_rows + 1)
    except sqlite3.OperationalError as e:
        if "interrupted" in str(e).lower():
            raise QueryTimeout(f"Query exceeded the {timeout_s:g}s time limit.")
        raise QueryError(str(e))
    except sqlite3.DatabaseError as e:
        msg = str(e)
        if "not authorized" in msg.lower() or "readonly" in msg.lower():
            raise GuardrailViolation("Blocked by the database sandbox (read-only).")
        raise QueryError(msg)
    finally:
        conn.close()
    truncated = len(rows) > max_rows
    return QueryResult(sql, columns, [list(r) for r in rows[:max_rows]], truncated,
                       int((time.monotonic() - started) * 1000))


__all__ = ["execute_readonly", "connect_readonly", "QueryResult", "QueryError",
           "QueryTimeout", "GuardrailViolation"]
