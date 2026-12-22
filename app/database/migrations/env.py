"""Alembic runs this file for every migration command."""
from alembic import context

from app.database.connection import get_engine
from app.database.models import Base


def run(connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


shared = context.config.attributes.get("connection")
if shared is not None:
    run(shared)
else:
    with get_engine().connect() as connection:
        run(connection)
