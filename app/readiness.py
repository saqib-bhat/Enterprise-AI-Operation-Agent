"""Check that the parts a question needs all work."""
from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from app.database.connection import get_engine, get_readonly_engine
from app.rag.retrieval import retrieve

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _newest_version() -> str | None:
    return ScriptDirectory.from_config(Config(Path(__file__).resolve().parents[1] / "alembic.ini")).get_current_head()


def _database() -> bool:
    """The tables are up to date, and the role that answers questions can read them."""
    with get_engine().connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
    with get_readonly_engine().connect() as connection:
        has_data = connection.scalar(text("SELECT EXISTS (SELECT FROM sales)"))
    return version == _newest_version() and bool(has_data)


def _search() -> bool:
    return bool(retrieve("When is stock reordered?").get("results"))


def check() -> dict[str, bool]:
    """Return each part and whether it works. The reason for a failure goes to the log only."""
    result = {}
    for name, works in (("database", _database), ("search", _search)):
        try:
            result[name] = works()
        except Exception as error:
            logger.error("readiness_failed part=%s category=%s", name, type(error).__name__)
            result[name] = False
    return result
