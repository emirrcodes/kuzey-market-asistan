"""Veritabanına giden tek kapı. Modelin yazdığı SQL yalnızca burada çalışır.

Koruma prompt'a bağlı değildir, üst üste beş katman vardır:
1. Dosya salt okunur açılır (mode=ro) ve yalnızca belleğe kopyalamak için kullanılır.
   Modelin SQL'i asıl dosyaya hiç bağlanmaz.
2. Bellekteki kopyada e-postalar boşaltılır. Olmayan veri hiçbir sorguyla okunamaz.
3. Yalnızca SELECT ya da WITH ile başlayan tek bir ifade kabul edilir.
4. SQLite authorizer, izin listesinde olmayan her işlemi ve customers.email
   sütununu sorgu daha çalışmadan reddeder.
5. Süre, satır ve değer boyutu sınırlıdır.

2. katman şunun için var: SQLite, USING ve NATURAL JOIN ile birleştirilen sütunları
authorizer'a sormaz. "SELECT * FROM customers a NATURAL FULL JOIN customers b"
sorgusu yalnızca 4. katman olsaydı bütün e-postaları döndürürdü.
"""

import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

TIMEOUT_SECONDS = 10
MAX_ROWS = 500
MAX_VALUE_BYTES = 1_000_000

FORBIDDEN_COLUMNS = {("customers", "email")}
FORBIDDEN_FUNCTIONS = {"load_extension"}

LEADING_COMMENTS = re.compile(r"\A(\s+|--[^\n]*(\n|\Z)|/\*.*?\*/)*", re.DOTALL)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")


class QueryError(Exception):
    """Sorgu reddedildi ya da hata verdi. Mesaj, düzeltmesi için modele geri verilir."""


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list]
    truncated: bool


def open_readonly(db_path: str) -> sqlite3.Connection:
    path = Path(db_path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Veritabanı bulunamadı: {db_path}")
    return sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)


def open_guarded(db_path: str) -> sqlite3.Connection:
    """Modelin SQL'i için bağlantı: e-postasız bellek kopyası, authorizer kalıcı olarak açık."""
    conn = sqlite3.connect(":memory:")
    with closing(open_readonly(db_path)) as source:
        source.backup(conn)
    for table, column in FORBIDDEN_COLUMNS:
        conn.execute(f"UPDATE {table} SET {column} = ''")
    conn.commit()
    conn.execute("PRAGMA query_only = ON")
    if hasattr(conn, "setlimit"):  # Python 3.11+
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE_BYTES)
    conn.set_authorizer(_authorize)
    return conn


def _authorize(action, arg1, arg2, _database, _source):
    """Varsayılan ret. Yalnızca okuma için gereken dört işlem türü geçer."""
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION:
        return sqlite3.SQLITE_DENY if arg2.lower() in FORBIDDEN_FUNCTIONS else sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ:
        table, column = arg1.lower(), (arg2 or "").lower()
        if table.startswith("sqlite_") or (table, column) in FORBIDDEN_COLUMNS:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def run_select(
    conn: sqlite3.Connection, sql: str, timeout: float = TIMEOUT_SECONDS, max_rows: int = MAX_ROWS
) -> QueryResult:
    body = LEADING_COMMENTS.sub("", sql, count=1)
    if not re.match(r"(select|with)\b", body, re.IGNORECASE):
        raise QueryError("Yalnızca SELECT sorgusu çalıştırılabilir.")

    deadline = time.monotonic() + timeout
    conn.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
    try:
        cursor = conn.execute(sql)  # execute() birden fazla ifadeyi kendisi reddeder
        rows = cursor.fetchmany(max_rows + 1)
    except (sqlite3.Error, sqlite3.Warning) as error:
        if "interrupted" in str(error):
            raise QueryError(f"Sorgu {timeout} saniyelik süre sınırını aştı.") from error
        raise QueryError(str(error)) from error
    finally:
        conn.set_progress_handler(None, 0)

    return QueryResult(
        columns=[column[0] for column in cursor.description],
        rows=[[_clean(value) for value in row] for row in rows[:max_rows]],
        truncated=len(rows) > max_rows,
    )


def _clean(value):
    if isinstance(value, bytes):  # JSON'a yazılabilsin
        value = value.decode("utf-8", "replace")
    return mask_emails(value) if isinstance(value, str) else value


def mask_emails(text: str) -> str:
    """Son katman: e-posta, serbest metin sütunlarından birinde geçse bile gösterilmez."""
    return EMAIL.sub("[e-posta gizlendi]", text)
