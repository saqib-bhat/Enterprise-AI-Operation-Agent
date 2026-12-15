from pathlib import Path
import sqlite3


def test_database_initialization_creates_db(tmp_path, monkeypatch):
    db_file = tmp_path / 'ops.db'
    # ensure DATABASE_URL uses this file
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{db_file}')
    # run initializer
    from scripts import initialize_database

    rc = initialize_database.initialize(database_url=None, data_dir=Path('data/raw'))
    assert rc == 0
    assert db_file.exists()


def test_tables_and_counts(tmp_path, monkeypatch):
    db_file = tmp_path / 'ops2.db'
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{db_file}')
    from scripts import initialize_database
    initialize_database.initialize(database_url=None, data_dir=Path('data/raw'))

    conn = sqlite3.connect(db_file)
    cur = conn.cursor()
    # check tables exist
    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = {r[0] for r in cur.fetchall()}
    assert 'vendors' in tables
    assert 'sales' in tables
    assert 'inventory' in tables

    # check row counts roughly match CSV
    cur.execute('SELECT COUNT(*) FROM vendors')
    vcount = cur.fetchone()[0]
    assert vcount == 500
    cur.execute('SELECT COUNT(*) FROM sales')
    scount = cur.fetchone()[0]
    assert scount == 5000
    cur.execute('SELECT COUNT(*) FROM inventory')
    icount = cur.fetchone()[0]
    assert icount == 2000

    conn.close()


def test_stored_figures_equal_the_exact_csv_totals(tmp_path):
    import csv
    from decimal import Decimal

    for table, column in (('sales', 'revenue'), ('inventory', 'total_cost')):
        with open(f'data/raw/{table}.csv', encoding='utf-8', newline='') as file:
            exact = sum(Decimal(row[column]) for row in csv.DictReader(file))
        with sqlite3.connect('data/operations.db') as conn:
            stored = conn.execute(f'SELECT SUM({column}) FROM {table}').fetchone()[0]
        assert Decimal(stored).quantize(Decimal('0.01')) == exact


def test_bad_rows_are_reported_and_good_rows_kept(tmp_path, capsys):
    import shutil

    from scripts import initialize_database

    for name in ('vendors', 'inventory'):
        shutil.copy(f'data/raw/{name}.csv', tmp_path)
    (tmp_path / 'sales.csv').write_text(
        'order_id,date,product_id,product_name,category,quantity,unit_price,revenue,region\n'
        'A1,2025-01-01,P1,Coil,Raw,2,1.50,3.00,Europe\n'
        'A2,2025-01-01,P1,Coil,Raw,two,1.50,3.00,Europe\n'
        'A3,2025-13-01,P1,Coil,Raw,2,1.50,3.00,Europe\n'
        'A4,2025-01-01,P1,Coil,Raw,2,1.50,9.00,Europe\n'
        'A1,2025-01-01,P1,Coil,Raw,2,1.50,3.00,Europe\n'
        'A5,2025-01-01,P1,Coil,Raw,1,1.50,1.50,Europe\n', encoding='utf-8')
    url = f'sqlite:///{tmp_path / "bad.db"}'

    assert initialize_database.initialize(database_url=url, data_dir=tmp_path) == 1
    output = capsys.readouterr().out
    assert 'Loaded 2 sales rows' in output
    for expected in ('line 3: quantity', 'line 4: date', 'line 5: revenue is not', 'line 6: order_id A1 occurs twice'):
        assert expected in output
    with sqlite3.connect(tmp_path / 'bad.db') as conn:
        assert conn.execute('SELECT order_id FROM sales ORDER BY 1').fetchall() == [('A1',), ('A5',)]
