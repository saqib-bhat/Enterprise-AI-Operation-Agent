"""Usage limits, counted in PostgreSQL so that they survive a restart and cover every server process."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.dialects.postgresql import insert

from app.database.connection import get_session
from app.database.models import UsageCounter


def seconds_left(window_seconds: int) -> int:
    return window_seconds - int(datetime.now(timezone.utc).timestamp()) % window_seconds


def consume(name: str, limit: int, window_seconds: int) -> bool:
    """Count one use of `name`. Return False if this time window is already full."""
    if limit < 1:
        return False
    now = int(datetime.now(timezone.utc).timestamp())
    window = datetime.fromtimestamp(now - now % window_seconds, timezone.utc)
    # One statement, so that requests arriving together cannot pass the limit.
    statement = (
        insert(UsageCounter)
        .values(name=name, window_start=window, count=1)
        .on_conflict_do_update(
            index_elements=[UsageCounter.name, UsageCounter.window_start],
            set_={"count": UsageCounter.count + 1},
            where=UsageCounter.count < limit)
        .returning(UsageCounter.count))
    with get_session() as session, session.begin():
        return session.scalar(statement) is not None
