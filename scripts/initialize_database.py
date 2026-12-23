"""Prepare the PostgreSQL database: create the tables, open the read-only role and load the CSV files.

Safe to run again. Existing rows are updated, so stock goes back to the figures in
stock.csv. Users and purchase orders are left alone.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import Engine, make_url

# ensure workspace root is importable when running as script
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import settings
from app.database import repository
from app.database.connection import get_engine, get_session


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


def initialize(data_dir: Path = ROOT / "data" / "raw", engine: Engine | None = None) -> int:
    files = [data_dir / f"{name}.csv" for name in _LOADERS]
    if not all(path.exists() for path in files):
        print("ERROR: expected CSV files not found in", data_dir)
        return 2
    engine = engine or get_engine()
    migrate(engine)
    open_reader_role(engine)

    rejected = 0
    with get_session(engine) as session:
        for path, load in zip(files, _LOADERS.values()):
            report = load(path, session)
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
    return initialize(parser.parse_args().data)


if __name__ == "__main__":
    raise SystemExit(main())
