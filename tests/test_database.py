"""Tables, data loading and the exactness of stored figures."""
import csv
import shutil
from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.database.connection import get_engine
from scripts import initialize_database

RAW = Path("data/raw")


def _all(engine, query):
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(text(query))]


def test_tables_hold_every_csv_row():
    for table, expected in (("vendors", 500), ("sales", 5000), ("inventory", 2000), ("products", 25), ("stock", 100)):
        assert _all(get_engine(), f"SELECT COUNT(*) FROM {table}") == [(expected,)]


def test_stored_figures_equal_the_exact_csv_totals():
    for table, column in (("sales", "revenue"), ("inventory", "total_cost")):
        with (RAW / f"{table}.csv").open(encoding="utf-8", newline="") as file:
            exact = sum(Decimal(row[column]) for row in csv.DictReader(file))
        assert _all(get_engine(), f"SELECT SUM({column}) FROM {table}") == [(exact,)]


def test_loading_again_keeps_the_same_rows_and_the_orders():
    engine = get_engine()
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO purchase_orders (request_key, status, version, warehouse, vendor_id, requested_by, created_at,"
            " attempts) VALUES ('keep-me', 'pending', 1, 'WH-A', 'V0001', 'agent', now(), 0)"))
    assert initialize_database.initialize() == 0
    assert _all(engine, "SELECT COUNT(*) FROM sales") == [(5000,)]
    assert _all(engine, "SELECT warehouse FROM purchase_orders WHERE request_key = 'keep-me'") == [("WH-A",)]
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM purchase_orders WHERE request_key = 'keep-me'"))


def test_migrations_match_the_models_and_can_be_undone(new_database):
    engine = create_engine(new_database("ops_migration_test"))
    initialize_database.migrate(engine)
    config = Config("alembic.ini")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.check(config)
        command.downgrade(config, "base")
    assert inspect(engine).get_table_names() == ["alembic_version"]
    engine.dispose()


def test_used_approval_requests_survive_the_move_to_orders(new_database):
    engine = create_engine(new_database("ops_archive_test"))
    config = Config("alembic.ini")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0002")
        connection.execute(text(
            "INSERT INTO approval_requests (id, action_type, title, payload, status, requested_by, created_at) "
            "VALUES ('old', 'purchase_order', 'Order', '{}', 'pending', 'agent', now())"))
        command.upgrade(config, "head")
        assert connection.scalar(text("SELECT id FROM approval_requests_archive")) == "old"
        command.downgrade(config, "0002")
        assert connection.scalar(text("SELECT id FROM approval_requests")) == "old"
    engine.dispose()


def test_bad_rows_are_reported_and_good_rows_kept(tmp_path, capsys, new_database):
    for name in ("vendors", "inventory", "products", "stock", "vendor_quotes"):
        shutil.copy(RAW / f"{name}.csv", tmp_path)
    (tmp_path / "sales.csv").write_text(
        "order_id,date,product_id,product_name,category,quantity,unit_price,revenue,region\n"
        "A1,2025-01-01,P1,Coil,Raw,2,1.50,3.00,Europe\n"
        "A2,2025-01-01,P1,Coil,Raw,two,1.50,3.00,Europe\n"
        "A3,2025-13-01,P1,Coil,Raw,2,1.50,3.00,Europe\n"
        "A4,2025-01-01,P1,Coil,Raw,2,1.50,9.00,Europe\n"
        "A1,2025-01-01,P1,Coil,Raw,2,1.50,3.00,Europe\n"
        "A5,2025-01-01,P1,Coil,Raw,1,1.50,1.50,Europe\n", encoding="utf-8")
    engine = create_engine(new_database("ops_bad_rows_test"))

    assert initialize_database.initialize(tmp_path, engine) == 1
    output = capsys.readouterr().out
    assert "Loaded 2 sales rows" in output
    for expected in ("line 3: quantity", "line 4: date", "line 5: revenue is not", "line 6: order_id A1 occurs twice"):
        assert expected in output
    assert _all(engine, "SELECT order_id FROM sales ORDER BY 1") == [("A1",), ("A5",)]
    engine.dispose()


def test_changed_loads_only_files_with_new_content(tmp_path, capsys, new_database):
    engine = create_engine(new_database("operations_changed_test"))
    for path in Path("data/raw").glob("*.csv"):
        shutil.copy(path, tmp_path)
    assert initialize_database.initialize(tmp_path, engine, only_changed=True) == 0
    with engine.begin() as connection:
        connection.execute(text("UPDATE stock SET on_hand = 999"))
    capsys.readouterr()

    with (tmp_path / "vendors.csv").open("a", encoding="utf-8") as file:
        file.write("\n")
    assert initialize_database.initialize(tmp_path, engine, only_changed=True) == 0
    output = capsys.readouterr().out
    assert "vendors" in output and "stock" not in output and "sales" not in output
    assert _all(engine, "SELECT DISTINCT on_hand FROM stock") == [(999,)]
    # A normal run puts the stock back.
    assert initialize_database.initialize(tmp_path, engine) == 0
    assert _all(engine, "SELECT DISTINCT on_hand FROM stock") != [(999,)]
    engine.dispose()


def test_the_public_web_roles_of_a_host_lose_access():
    engine, role = get_engine(), "ops_test_web_role"
    with engine.begin() as connection:
        connection.execute(text(f"DROP ROLE IF EXISTS {role}"))
        connection.execute(text(f"CREATE ROLE {role}"))
    try:
        with engine.begin() as connection:
            connection.execute(text(f"GRANT ALL ON ALL TABLES IN SCHEMA public TO {role}"))
            connection.execute(text(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO {role}"))
        initialize_database.close_web_roles(engine, (role, "a_role_that_does_not_exist"))
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE added_later (id int)"))
        assert _all(engine, f"SELECT bool_or(has_table_privilege('{role}', oid, 'SELECT, INSERT, UPDATE, DELETE')) "
                            "FROM pg_class WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace") == [(False,)]
    finally:
        with engine.begin() as connection:
            connection.execute(text("DROP TABLE IF EXISTS added_later"))
            connection.execute(text(f"DROP OWNED BY {role}"))
            connection.execute(text(f"DROP ROLE {role}"))
