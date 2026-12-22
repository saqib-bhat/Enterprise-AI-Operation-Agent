"""Give the tests their own PostgreSQL database, so they never touch real data."""
import os

import pytest
from sqlalchemy import create_engine, make_url, text

from app.config import settings
from app.database.connection import get_engine, get_readonly_engine
from scripts.initialize_database import initialize


def _rename(url: str, name: str) -> str:
    return make_url(url).set(database=name).render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def new_database():
    """Return a function that creates an empty database and gives its address."""
    server = create_engine(settings.database_url, isolation_level="AUTOCOMMIT")
    created = []

    def create(name: str) -> str:
        with server.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        created.append(name)
        return _rename(settings.database_url, name)

    yield create
    with server.connect() as connection:
        for name in created:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture(scope="session", autouse=True)
def test_database(new_database):
    name = f"{make_url(settings.database_url).database}_test"
    owner, reader = new_database(name), _rename(settings.readonly_database_url, name)
    settings.database_url, settings.readonly_database_url = owner, reader
    # Some tests start a second Python process, which reads the environment.
    os.environ.update(DATABASE_URL=owner, READONLY_DATABASE_URL=reader)
    assert initialize() == 0
    yield
    # Open connections would block the database from being dropped.
    get_engine().dispose()
    get_readonly_engine().dispose()
