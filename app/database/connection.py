"""Connections to PostgreSQL. Each address gets one pooled engine."""
from __future__ import annotations

from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from app.config import settings


@lru_cache
def _engine(url: str) -> Engine:
    # prepare_threshold=0 prepares every query, and PostgreSQL prepares only one statement at a time.
    # That is what stops a second statement after a semicolon.
    # At most 10 connections per role. Free database plans allow about 15.
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5, connect_args={"prepare_threshold": 0, "connect_timeout": 10})


def get_engine(database_url: str | None = None) -> Engine:
    return _engine(database_url or settings.database_url)


def get_readonly_engine() -> Engine:
    return _engine(settings.readonly_database_url)


def get_session(engine: Engine | None = None) -> Session:
    return Session(engine or get_engine(), expire_on_commit=False)
