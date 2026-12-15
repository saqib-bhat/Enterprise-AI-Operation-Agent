from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, Sequence

from app.config import settings


_READ_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
}
if hasattr(sqlite3, "SQLITE_RECURSIVE"):
    _READ_ACTIONS.add(sqlite3.SQLITE_RECURSIVE)
_ALLOWED_TABLES = {"sales", "inventory", "vendors"}
_ALLOWED_FUNCTIONS = {
    "abs", "avg", "coalesce", "count", "date", "ifnull", "length",
    "lower", "max", "min", "round", "strftime", "substr", "sum",
    "total", "upper",
}


def _get_sqlite_path(database_url: str | None) -> str:
    value = database_url or os.environ.get("DATABASE_URL") or settings.database_url
    if value == "sqlite:///:memory:":
        return ":memory:"
    if value.startswith("sqlite:///"):
        value = value[len("sqlite:///"):]
    return value


def _authorize(action: int, arg1: str | None, arg2: str | None,
               database: str | None, source: str | None) -> int:
    del database, source
    if action not in _READ_ACTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_READ and arg1 not in _ALLOWED_TABLES:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION:
        function = (arg2 or arg1 or "").lower()
        if function not in _ALLOWED_FUNCTIONS:
            return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def execute_select(
    query: str, database_url: str | None = None, params: Sequence[Any] = (),
) -> Dict[str, Any]:
    """Execute one bounded, read-only SQLite query against approved business tables."""
    if not isinstance(query, str) or not query.strip():
        return {"success": False, "error": "Query must be a non-empty string"}

    db_path = _get_sqlite_path(database_url)
    conn: sqlite3.Connection | None = None
    deadline = time.monotonic() + settings.sql_execution_timeout_ms / 1000
    try:
        if db_path == ":memory:":
            conn = sqlite3.connect(":memory:", timeout=0.1)
        else:
            uri = Path(db_path).expanduser().resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=0.1)
        conn.execute("PRAGMA query_only = ON")
        conn.set_authorizer(_authorize)
        conn.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        cursor = conn.execute(query, params)
        columns = [item[0] for item in (cursor.description or [])]
        rows = cursor.fetchmany(settings.sql_max_rows + 1)
        if time.monotonic() >= deadline:
            return {"success": False, "error": "Query execution timed out"}
        truncated = len(rows) > settings.sql_max_rows
        rows = rows[:settings.sql_max_rows]
        return {
            "success": True,
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
        }
    except sqlite3.OperationalError as exc:
        message = str(exc).lower()
        if "interrupted" in message or time.monotonic() >= deadline:
            error = "Query execution timed out"
        elif "not authorized" in message or "authorization denied" in message:
            error = "SQL operation is not permitted"
        elif "one statement" in message or "multiple" in message:
            error = "Multiple statements are not allowed"
        else:
            error = "Query could not be executed"
        return {"success": False, "error": error}
    except sqlite3.Error as exc:
        if "one statement" in str(exc).lower():
            error = "Multiple statements are not allowed"
        else:
            error = "Query could not be executed"
        return {"success": False, "error": error}
    except Exception:
        return {"success": False, "error": "Database query failed"}
    finally:
        if conn is not None:
            conn.close()
