"""Give the tests their own PostgreSQL database, so they never touch real data."""
import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, make_url, text

from app.api.access import SESSION_COOKIE
from app.api.main import app
from app.auth import store as users
from app.config import settings
from app.database.connection import get_engine, get_readonly_engine, get_session
from app.database.models import UsageCounter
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


@pytest.fixture
def visitor():
    """A browser that has not signed in. It uses https, because the session cookie is secure."""
    with get_session() as session, session.begin():
        session.execute(delete(UsageCounter))
    return lambda: TestClient(app, base_url="https://testserver")


@pytest.fixture
def sign_in(visitor):
    """Return a function that gives a client signed in as a user of this role."""
    def start(role: str, username: str | None = None) -> TestClient:
        name = username or f"test-{role}"
        users.save_user(name, role)
        with get_session() as session:
            user_id = session.scalar(text("SELECT id FROM users WHERE username = :name"), {"name": name})
            # Only demo accounts lack a password. Give this one a value that no password matches.
            session.execute(text("UPDATE users SET password_hash = 'unusable' WHERE id = :id"), {"id": user_id})
            session.commit()
        client = visitor()
        client.cookies.set(SESSION_COOKIE, users._start_session(user_id))
        return client
    return start
