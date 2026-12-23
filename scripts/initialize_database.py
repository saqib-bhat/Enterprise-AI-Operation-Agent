"""Prepare the PostgreSQL database: create the tables, open the read-only role and load the CSV files.

Safe to run again. Existing rows are updated, so stock goes back to the figures in
stock.csv. Users and purchase orders are left alone. A server that starts often can
pass --changed to skip the files it has already loaded.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import Engine, make_url, text

# ensure workspace root is importable when running as script
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import settings
from app.database import repository
from app.database.connection import get_engine, get_session
from app.database.models import LoadedFile


# In this order, because stock and quotes refer to products and vendors.
_LOADERS = {
    "vendors": repository.load_vendors_from_csv,
    "sales": repository.load_sales_from_csv,
    "inventory": repository.load_inventory_from_csv,
    "products": repository.load_products_from_csv,
    "stock": repository.load_stock_from_csv,
    "vendor_quotes": repository.load_vendor_quotes_from_csv,
}


def migrate(engine: Engine) -> None:
    """Bring the tables up to the newest version."""
    config = Config(ROOT / "alembic.ini")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


def open_reader_role(engine: Engine) -> None:
    """Let ops_reader log in with the password from READONLY_DATABASE_URL."""
    password = make_url(settings.readonly_database_url).password
    if not password:
        raise SystemExit("ERROR: READONLY_DATABASE_URL needs a password")
    with engine.begin() as connection:
        # ALTER ROLE takes no bound values, so psycopg quotes the password.
        statement = sql.SQL("ALTER ROLE ops_reader LOGIN PASSWORD {}").format(sql.Literal(password))
        connection.connection.cursor().execute(statement)  # type: ignore[call-overload]


def close_web_roles(engine: Engine, roles: tuple[str, ...] = ("anon", "authenticated")) -> None:
    """Take every right away from the roles behind Supabase's public web API.

    Supabase lets them read new tables in the public schema by default. This app never uses that API, and it would
    hand out the users table to anyone who has the project's public key. Other hosts do not have these roles.
    """
    with engine.begin() as connection:
        for role in connection.scalars(text("SELECT rolname FROM pg_roles WHERE rolname = ANY(:roles)"),
                                       {"roles": list(roles)}).all():
            name = connection.dialect.identifier_preparer.quote(role)
            for kind in ("TABLES", "SEQUENCES", "FUNCTIONS"):
                connection.execute(text(f"REVOKE ALL ON ALL {kind} IN SCHEMA public FROM {name}"))
                connection.execute(text(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON {kind} FROM {name}"))


def initialize(data_dir: Path = ROOT / "data" / "raw", engine: Engine | None = None, only_changed: bool = False) -> int:
    files = [data_dir / f"{name}.csv" for name in _LOADERS]
    if not all(path.exists() for path in files):
        print("ERROR: expected CSV files not found in", data_dir)
        return 2
    engine = engine or get_engine()
    migrate(engine)
    open_reader_role(engine)
    close_web_roles(engine)

    rejected = 0
    with get_session(engine) as session:
        for path, load in zip(files, _LOADERS.values()):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            stored = session.get(LoadedFile, path.stem)
            if only_changed and stored and stored.sha256 == digest:
                continue
            report = load(path, session)
            if not report.rejected:
                session.merge(LoadedFile(name=path.stem, sha256=digest))
                session.commit()
            print(f"Loaded {report.loaded} {path.stem} rows from {path}, rejected {len(report.rejected)}")
            for reason in report.rejected:
                print("  REJECTED", reason)
            rejected += len(report.rejected)

    if rejected:
        # The good rows are stored. The exit code tells scripts and CI that the files need attention.
        print(f"ERROR: {rejected} rows were rejected")
        return 1
    print("Initialization complete")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", help="Path to the CSV folder", type=Path, default=ROOT / "data" / "raw")
    parser.add_argument("--changed", help="Load only files that changed since the last run", action="store_true")
    arguments = parser.parse_args()
    return initialize(arguments.data, only_changed=arguments.changed)


if __name__ == "__main__":
    raise SystemExit(main())
