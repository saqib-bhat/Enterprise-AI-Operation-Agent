from app.tools.sql_tool import execute_select
import sqlite3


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


def test_readonly_database_and_authorizer_deny_operations():
    for query in (
        'PRAGMA user_version',
        "ATTACH DATABASE ':memory:' AS extra",
        'CREATE TABLE bypass(id INTEGER)',
        'BEGIN',
        'SELECT * FROM sqlite_master',
        'SELECT load_extension(\'x\')',
        'SELECT * FROM customer_secrets',
    ):
        result = execute_select(query)
        assert result['success'] is False, query


def test_mutation_hidden_by_cte_or_comments_is_denied():
    queries = (
        'WITH x AS (SELECT 1) DELETE FROM sales',
        '/* benign */ UPDATE sales SET quantity = 0',
        'REPLACE INTO sales(order_id) VALUES (\'x\')',
        'VACUUM',
    )
    for query in queries:
        assert execute_select(query)['success'] is False


def test_denied_operations_do_not_change_the_database(tmp_path):
    database = tmp_path / 'readonly-operations.sqlite'
    with sqlite3.connect(database) as connection:
        connection.execute('CREATE TABLE sales (order_id TEXT)')
        connection.execute('CREATE TABLE customer_secrets (value TEXT)')
        connection.execute("INSERT INTO sales VALUES ('original')")
        connection.execute("INSERT INTO customer_secrets VALUES ('private')")

    before = execute_select('SELECT COUNT(*) FROM sales', str(database))
    assert before['success'] is True and before['rows'][0][0] == 1
    for query in (
        "INSERT INTO sales VALUES ('changed')",
        "UPDATE sales SET order_id = 'changed'",
        'DELETE FROM sales',
        'DROP TABLE sales',
        'ALTER TABLE sales RENAME TO renamed',
        'SELECT 1; DELETE FROM sales',
    ):
        assert execute_select(query, str(database))['success'] is False
    after = execute_select('SELECT order_id FROM sales', str(database))
    assert after['success'] is True
    assert after['rows'] == [('original',)]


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


def test_errors_do_not_expose_database_path(tmp_path):
    missing = tmp_path / 'private-business.sqlite'
    result = execute_select('SELECT * FROM sales', str(missing))
    assert result['success'] is False
    assert str(missing) not in result['error']
