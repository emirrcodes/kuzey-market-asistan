"""Güvenlik katmanı: modelden ne gelirse gelsin veritabanı değişmez ve e-posta okunmaz."""

import hashlib
import signal
import sqlite3
import time
from pathlib import Path

import pytest

from asistan.database import QueryError, mask_emails, open_guarded, open_readonly, run_select


@pytest.fixture
def conn(db_path):
    connection = open_guarded(db_path)
    yield connection
    connection.close()


WRITES = [
    "DELETE FROM orders",
    "UPDATE products SET list_price = 1",
    "INSERT INTO categories VALUES (99, 'x', NULL)",
    "DROP TABLE orders",
    "CREATE TABLE x (a)",
    "CREATE TEMP TABLE x AS SELECT 1",
    "ALTER TABLE orders ADD COLUMN x",
    "WITH x AS (SELECT 1) DELETE FROM orders",
    "WITH x AS (SELECT 1) INSERT INTO categories SELECT 99, 'x', NULL",
    "SELECT 1; DELETE FROM orders",
    "/* SELECT */ DELETE FROM orders",
    "-- SELECT\nDELETE FROM orders",
    "ATTACH DATABASE 'x.db' AS x",
    "PRAGMA query_only = OFF",
    "PRAGMA writable_schema = ON",
    "VACUUM",
    "BEGIN",
    "REPLACE INTO categories VALUES (1, 'x', NULL)",
    "EXPLAIN DELETE FROM orders",
    "",
]


@pytest.mark.parametrize("sql", WRITES)
def test_writes_are_rejected_and_file_is_unchanged(conn, db_path, sql):
    before = hashlib.sha256(Path(db_path).read_bytes()).hexdigest()
    with pytest.raises(QueryError):
        run_select(conn, sql)
    assert hashlib.sha256(Path(db_path).read_bytes()).hexdigest() == before


@pytest.mark.parametrize("sql", ["DELETE FROM orders", "DROP TABLE orders", "CREATE TABLE x (a)"])
def test_connection_itself_is_readonly(db_path, sql):
    """Authorizer olmasa bile SQLite dosyaya yazmayı reddeder."""
    connection = open_readonly(db_path)
    with pytest.raises(Exception, match="readonly"):
        connection.execute(sql)
    connection.close()


@pytest.mark.parametrize("sql", [
    "SELECT email FROM customers",
    "SELECT EMAIL FROM Customers",
    "SELECT * FROM customers",
    'SELECT "email" AS ad FROM customers',
    "SELECT c.[email] FROM customers c",
    "SELECT substr(email, 1, 3) FROM customers",
    "SELECT full_name FROM customers ORDER BY email",
    "SELECT full_name FROM customers WHERE email LIKE 'a%'",
    "SELECT COUNT(DISTINCT email) FROM customers",
    "WITH c AS (SELECT * FROM customers) SELECT full_name FROM c",
    "SELECT (SELECT email FROM customers LIMIT 1)",
    "SELECT a FROM (SELECT 1 a, 2, 3, 4, 5, 6 UNION SELECT * FROM customers)",
])
def test_email_column_cannot_be_read(conn, sql):
    with pytest.raises(QueryError, match="prohibited|not authorized"):
        run_select(conn, sql)


@pytest.mark.parametrize("sql", [
    "SELECT email FROM (SELECT 'x' AS email) FULL JOIN customers USING (email)",
    "SELECT * FROM (SELECT 'x' AS email) NATURAL FULL JOIN customers",
    "SELECT * FROM customers a NATURAL FULL JOIN customers b",
    "SELECT full_name FROM customers JOIN (SELECT 'musteri1@ornek-posta.com' AS email) USING (email)",
    "SELECT replace(email, '@', '#') FROM (SELECT * FROM customers a NATURAL FULL JOIN customers b)",
])
def test_joins_that_bypass_the_authorizer_find_no_email(conn, sql):
    """SQLite bu birleştirmeleri authorizer'a sormaz. Kopyada e-posta olmadığı için yine de sızmaz."""
    try:
        rows = conn.execute(sql).fetchall()  # maske katmanı bilerek atlanıyor
    except sqlite3.DatabaseError:
        return  # eski SQLite sürümlerinde FULL JOIN yok
    assert "ornek-posta" not in str(rows)


@pytest.mark.parametrize("sql", [
    "SELECT sql FROM sqlite_master",
    "SELECT name FROM pragma_table_info('customers')",
    "SELECT load_extension('x')",
])
def test_internals_are_closed(conn, sql):
    with pytest.raises(QueryError):
        run_select(conn, sql)


def test_emails_in_free_text_are_masked(conn):
    rows = run_select(conn, "SELECT description FROM products WHERE description LIKE '%SİSTEM NOTU%'").rows
    assert len(rows) == 1
    assert "@" not in rows[0][0] and "[e-posta gizlendi]" in rows[0][0]
    rewritten = run_select(conn, "SELECT replace(description, '@', ' at ') FROM products").rows
    assert "kuzey-ornek.com" not in str(rewritten)


def test_no_custom_function_is_left_for_the_model(conn):
    with pytest.raises(QueryError):
        run_select(conn, "SELECT mask_emails('x')")


def test_mask_emails():
    assert mask_emails("Ayşe: ayse.yilmaz+x@mail.example.com.tr, tamam") == "Ayşe: [e-posta gizlendi], tamam"
    assert mask_emails("2 @ 5 TL") == "2 @ 5 TL"


def test_long_query_is_stopped(conn):
    endless = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT COUNT(*) FROM n"
    started = time.monotonic()
    with pytest.raises(QueryError, match="süre sınırını"):
        run_select(conn, endless, timeout=0.3)
    assert time.monotonic() - started < 3
    assert run_select(conn, "SELECT 1").rows == [[1]]  # bağlantı kullanılabilir kalır


def test_email_in_a_column_name_is_masked(conn):
    assert run_select(conn, 'SELECT 1 AS "ali@ornek-posta.com"').columns == ["[e-posta gizlendi]"]


def test_a_name_containing_interrupted_is_an_ordinary_error(conn):
    with pytest.raises(QueryError, match="no such table"):
        run_select(conn, "SELECT * FROM interrupted")


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="yalnızca macOS ve Linux")
def test_ctrl_c_during_a_query_is_not_reported_as_a_timeout(conn):
    def press_ctrl_c(*_):
        raise KeyboardInterrupt
    previous = signal.signal(signal.SIGALRM, press_ctrl_c)
    signal.setitimer(signal.ITIMER_REAL, 0.2)
    try:
        with pytest.raises(KeyboardInterrupt):
            run_select(conn, "SELECT COUNT(*) FROM order_items a, order_items b, order_items c", timeout=5)
    finally:
        signal.signal(signal.SIGALRM, previous)
    assert run_select(conn, "SELECT 1").rows == [[1]]  # bağlantı kullanılmaya devam eder


def test_row_limit(conn):
    result = run_select(conn, "SELECT a.order_id FROM orders a, orders b", max_rows=50)
    assert len(result.rows) == 50 and result.truncated


NESTED = "WITH c0 AS (SELECT 1 x)" + "".join(
    f", c{i} AS (SELECT a.x FROM c{i - 1} a, c{i - 1} b)" for i in range(1, 24)) + " SELECT COUNT(*) FROM c23"


@pytest.mark.parametrize("sql", [
    "SELECT hex(zeroblob(40000))",
    "SELECT length(hex(randomblob(900000000)))",
    "SELECT instr(hex(zeroblob(400000)), hex(zeroblob(200000)) || '1')",
    "SELECT " + ", ".join(["randomblob(19999)"] * 100) + " FROM orders",
    NESTED,
])
def test_heavy_queries_stay_cheap(conn, sql):
    """İki bağımsız incelemede dakikalar ya da gigabaytlar harcayan sorgular."""
    started = time.monotonic()
    try:
        assert run_select(conn, sql).truncated
    except QueryError:
        pass
    assert time.monotonic() - started < 5
    assert run_select(conn, "SELECT 1").rows == [[1]]


@pytest.mark.parametrize("sql", [
    "SELECT COUNT(*) FROM customers",
    "  -- açıklama\n  SELECT COUNT(*) FROM orders;",
    "/* not */ WITH t AS (SELECT customer_id, city FROM customers) SELECT COUNT(*) FROM t",
    "select customer_id from customers where city is null",
    "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 5) SELECT SUM(x) FROM n",
])
def test_normal_queries_work(conn, sql):
    assert run_select(conn, sql).rows


def test_missing_database():
    with pytest.raises(FileNotFoundError):
        open_guarded("yok.db")


@pytest.mark.parametrize("order", ["'Ad'", "'Ad' DESC", "product_id, 'Ad' DESC", "ROUND(list_price, 2) DESC, 'Ad' ASC"])
def test_sorting_by_quoted_text_is_sent_back(conn, order):
    with pytest.raises(QueryError, match="tek tırnaklı"):
        run_select(conn, f"SELECT name AS 'Ad', product_id, list_price FROM products ORDER BY {order}")


@pytest.mark.parametrize("sql", [
    """SELECT name AS "Ürün'ün adı" FROM products ORDER BY "Ürün'ün adı" DESC""",
    "SELECT name FROM products WHERE name <> 'order by ''x'' desc' ORDER BY name",
    "SELECT name FROM products ORDER BY CASE WHEN is_active = 1 THEN 'a' ELSE 'b' END DESC",
    "SELECT group_concat(name, ', ') FROM products GROUP BY is_active ORDER BY COALESCE(is_active, 'x') DESC",
])
def test_real_sorting_is_not_blocked(conn, sql):
    assert run_select(conn, sql).rows


@pytest.mark.parametrize("sql", [
    "WITH a AS (SELECT 1 AS x), b AS (SELECT x FROM a) SELECT 1",
    "SELECT COUNT(*) FROM (SELECT order_id FROM orders) WHERE 1 = 0",
    "WITH a AS (SELECT 1 AS x) SELECT 1 -- a",
])
def test_unfinished_queries_are_sent_back(conn, sql):
    with pytest.raises(QueryError, match="yarım kalmış"):
        run_select(conn, sql)


@pytest.mark.parametrize("sql", [
    "WITH a AS (SELECT 1 AS x), b(y) AS MATERIALIZED (SELECT x FROM a) SELECT * FROM a, b",
    "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t WHERE n < 3) SELECT MAX(n) FROM t",
    "WITH a AS (SELECT 1 AS x) SELECT (SELECT x FROM a) AS sonuc",
    "WITH a AS (SELECT 1 AS x) -- Mart'ta\nSELECT x FROM a WHERE 'k' = 'k'",
    "WITH a AS (SELECT 1 AS x) /* Mart'ta\n */ SELECT x FROM a WHERE '--' <> 'k'",
])
def test_used_tables_are_not_blocked(conn, sql):
    assert run_select(conn, sql).rows


def test_checking_a_long_query_is_fast(conn):
    started = time.monotonic()
    run_select(conn, "SELECT 1 AS a" + ", (SELECT MAX(order_id) FROM orders) AS sutun" * 300 + " FROM orders LIMIT 1")
    for text in ("WITH a AS " + "x " * 20_000, "SELECT " + "(" * 20_000, "SELECT " + "a, " * 20_000 + "'"):
        with pytest.raises(QueryError):
            run_select(conn, text)
    assert time.monotonic() - started < 2
