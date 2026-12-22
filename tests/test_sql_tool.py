import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from app.database.connection import get_readonly_engine
from app.tools.sql_tool import execute_select


def test_valid_select():
    res = execute_select('SELECT COUNT(*) as cnt FROM sales')
    assert res['success'] is True
    assert 'columns' in res and 'rows' in res


def test_select_aggregation():
    res = execute_select('SELECT category, SUM(quantity) as total_qty FROM sales GROUP BY category')
    assert res['success'] is True
    assert any('total_qty' in c or 'total_qty' for c in res['columns'])


def test_invalid_sql_handled():
    res = execute_select('SELEC * FROM sales')
    assert res['success'] is False


def test_reject_insert_update_delete_drop_alter():
    for stmt in ['INSERT INTO sales(order_id) VALUES(\'x\')', 'UPDATE sales SET quantity=1', 'DELETE FROM sales', 'DROP TABLE sales', 'ALTER TABLE sales RENAME TO s2']:
        res = execute_select(stmt)
        assert res['success'] is False


def test_reject_multiple_statements():
    res = execute_select('SELECT 1; SELECT 2')
    assert res['success'] is False


def test_cte_and_sql_comments_are_readable():
    res = execute_select('-- harmless comment\nWITH sample AS (SELECT COUNT(*) AS n FROM sales) SELECT n FROM sample')
    assert res['success'] is True
    assert res['rows']


def test_quoted_identifiers_are_supported():
    res = execute_select('SELECT "category" FROM sales LIMIT 1')
    assert res['success'] is True


def test_the_reader_role_cannot_change_anything_or_read_other_tables():
    for query in (
        "INSERT INTO sales(order_id) VALUES ('x')",
        "UPDATE sales SET quantity = 0",
        "DELETE FROM sales",
        "/* benign */ DELETE FROM sales",
        "WITH gone AS (DELETE FROM sales RETURNING *) SELECT * FROM gone",
        "TRUNCATE sales",
        "DROP TABLE sales",
        "ALTER TABLE sales RENAME TO renamed",
        "CREATE TABLE bypass (id INTEGER)",
        "CREATE TEMP TABLE bypass (id INTEGER)",
        "SELECT * FROM approval_requests",
        "SELECT * FROM alembic_version",
        "SELECT rolpassword FROM pg_authid",
        "SELECT pg_read_file('/etc/passwd')",
        "COPY sales TO PROGRAM 'cat'",
        "SET ROLE ops",
    ):
        assert execute_select(query)["success"] is False, query
    assert execute_select("SELECT COUNT(*) FROM sales")["rows"] == [(5000,)]


def test_the_grants_alone_stop_writes_without_the_read_only_setting():
    with get_readonly_engine().connect() as connection:
        with pytest.raises(ProgrammingError, match="permission denied"):
            connection.execute(text("DELETE FROM sales"))


def test_a_query_cannot_lift_its_own_limits():
    lifted = execute_select("SELECT set_config('transaction_read_only', 'off', false)")
    assert lifted["success"] is False
    execute_select("SELECT set_config('statement_timeout', '0', false)")
    # The pool hands the same connection to the next query, so nothing may stick to it.
    assert execute_select("SELECT current_setting('statement_timeout')")["rows"] == [("5s",)]


def test_row_limit_is_enforced(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, 'sql_max_rows', 3)
    result = execute_select('WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x + 1 FROM n WHERE x < 10) SELECT x FROM n')
    assert result['success'] is True
    assert result['row_count'] == 3
    assert len(result['rows']) == 3
    assert result['truncated'] is True


def test_query_timeout_is_enforced(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, 'sql_execution_timeout_ms', 10)
    result = execute_select('WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x + 1 FROM n WHERE x < 100000000) SELECT SUM(x) FROM n')
    assert result['success'] is False
    assert result['error'] == 'Query execution timed out'


def test_values_come_back_as_plain_numbers_and_text():
    result = execute_select("SELECT revenue, date FROM sales WHERE order_id = %s", ["SO000001"])
    assert result["rows"] == [(432.64, "2025-09-25")]


def test_errors_do_not_expose_the_database_address(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "readonly_database_url", "postgresql+psycopg://someone:secret@127.0.0.1:1/private")
    result = execute_select("SELECT * FROM sales")
    assert result == {"success": False, "error": "Query could not be executed"}
