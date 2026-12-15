"""SQLite persistence for approval requests, isolated from operational data."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.config import settings


def _database_path(database_url: str | None = None) -> str:
    url = database_url or os.environ.get("APPROVAL_DATABASE_URL") or settings.approval_database_url
    if url == "sqlite:///:memory:":
        return ":memory:"
    if url.startswith("sqlite:///"):
        return url.removeprefix("sqlite:///")
    raise ValueError("Approval storage requires a sqlite:/// database URL")


def _connect(database_url: str | None = None) -> sqlite3.Connection:
    path = _database_path(database_url)
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 10000")
    connection.execute(
        """CREATE TABLE IF NOT EXISTS approval_requests (
            id TEXT PRIMARY KEY,
            action_type TEXT NOT NULL,
            title TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected')),
            requested_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            decided_by TEXT,
            decision_reason TEXT,
            decided_at TEXT
        )"""
    )
    return connection


@contextmanager
def _session(database_url: str | None = None):
    connection = _connect(database_url)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _serialize(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    item["payload"] = json.loads(item.pop("payload_json"))
    return item


def create_request(
    *, action_type: str, title: str, payload: dict[str, Any], requested_by: str,
    database_url: str | None = None,
) -> dict[str, Any]:
    request_id = str(uuid4())
    created_at = datetime.now(timezone.utc).isoformat()
    with _session(database_url) as connection:
        connection.execute(
            """INSERT INTO approval_requests
               (id, action_type, title, payload_json, status, requested_by, created_at)
               VALUES (?, ?, ?, ?, 'pending', ?, ?)""",
            (request_id, action_type, title, json.dumps(payload, allow_nan=False), requested_by, created_at),
        )
        row = connection.execute(
            "SELECT * FROM approval_requests WHERE id = ?", (request_id,)
        ).fetchone()
    return _serialize(row)


def get_request(request_id: str, database_url: str | None = None) -> dict[str, Any] | None:
    with _session(database_url) as connection:
        row = connection.execute(
            "SELECT * FROM approval_requests WHERE id = ?", (request_id,)
        ).fetchone()
    return _serialize(row) if row else None


def list_requests(status_filter: str | None = None, database_url: str | None = None) -> list[dict[str, Any]]:
    with _session(database_url) as connection:
        if status_filter:
            rows = connection.execute(
                "SELECT * FROM approval_requests WHERE status = ? ORDER BY created_at DESC, id",
                (status_filter,),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM approval_requests ORDER BY created_at DESC, id"
            ).fetchall()
    return [_serialize(row) for row in rows]


def decide_request(
    request_id: str, *, decision: str, reviewer: str, reason: str,
    database_url: str | None = None,
) -> dict[str, Any] | None:
    decided_at = datetime.now(timezone.utc).isoformat()
    with _session(database_url) as connection:
        cursor = connection.execute(
            """UPDATE approval_requests
               SET status = ?, decided_by = ?, decision_reason = ?, decided_at = ?
               WHERE id = ? AND status = 'pending'""",
            (decision, reviewer, reason, decided_at, request_id),
        )
        if cursor.rowcount == 0:
            exists = connection.execute(
                "SELECT 1 FROM approval_requests WHERE id = ?", (request_id,)
            ).fetchone()
            return None if not exists else {"conflict": True}
        row = connection.execute(
            "SELECT * FROM approval_requests WHERE id = ?", (request_id,)
        ).fetchone()
    return _serialize(row)