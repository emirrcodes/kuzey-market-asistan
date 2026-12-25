"""Veritabanına giden tek kapı. Modelin yazdığı SQL yalnızca burada çalışır.

Koruma prompt'a bağlı değildir, üst üste beş katman vardır:
1. Dosya salt okunur açılır (mode=ro) ve yalnızca belleğe kopyalamak için kullanılır.
   Modelin SQL'i asıl dosyaya hiç bağlanmaz.
2. Bellekteki kopyada customers.email boşaltılır, diğer metinlerde geçen e-postalar
   maskelenir. Olmayan veri hiçbir sorguyla okunamaz.
3. Yalnızca SELECT ya da WITH ile başlayan tek bir ifade kabul edilir.
4. SQLite authorizer, izin listesinde olmayan her işlemi ve customers.email
   sütununu sorgu daha çalışmadan reddeder.
5. Süre, satır sayısı, sonuç boyutu ve bellek sınırlıdır.

2. katman şunun için var: SQLite, USING ve NATURAL JOIN ile birleştirilen sütunları
authorizer'a sormaz. "SELECT * FROM customers a NATURAL FULL JOIN customers b"
sorgusu yalnızca 4. katman olsaydı bütün e-postaları döndürürdü.
"""

import re
import sqlite3
import time
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

TIMEOUT_SECONDS = 10
MAX_ROWS = 500
MAX_VALUE_BYTES = 20_000  # tek hücre
MAX_RESULT_CHARS = 1_000_000  # bütün sonuç
EXTRA_MEMORY_BYTES = 256 * 1024 * 1024  # SQLite'ın veritabanı kopyasına ek olarak kullanabileceği

FORBIDDEN_COLUMNS = {("customers", "email")}
FORBIDDEN_FUNCTIONS = {"load_extension"}

LEADING_COMMENTS = re.compile(r"\A(\s+|--[^\n]*(\n|\Z)|/\*.*?\*/)*", re.DOTALL)
EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(\.[\w-]+)+")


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
    _remove_emails(conn)
    conn.execute("PRAGMA query_only = ON")
    # Bu sınır bağlantıya değil, süreçteki bütün SQLite bağlantılarına uygulanır.
    conn.execute(f"PRAGMA hard_heap_limit = {Path(db_path).stat().st_size + EXTRA_MEMORY_BYTES}")
    if hasattr(conn, "setlimit"):  # Python 3.11+
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE_BYTES)
    conn.set_authorizer(_authorize)
    return conn


def _remove_emails(conn: sqlite3.Connection) -> None:
    for table, column in FORBIDDEN_COLUMNS:
        conn.execute(f"UPDATE {table} SET {column} = ''")
    conn.create_function("mask_emails", 1, mask_emails)
    text_columns = conn.execute("""SELECT t.name, c.name FROM sqlite_master t, pragma_table_info(t.name) c
        WHERE t.type = 'table' AND c.type = 'TEXT'""").fetchall()
    for table, column in text_columns:
        conn.execute(f'UPDATE "{table}" SET "{column}" = mask_emails("{column}") WHERE "{column}" LIKE \'%@%\'')
    conn.create_function("mask_emails", 1, None)  # modelin SQL'i özel fonksiyon kullanmasın
    conn.commit()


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

    if problem := silent_mistake(sql):
        raise QueryError(problem)

    deadline = time.monotonic() + timeout
    conn.set_progress_handler(lambda: time.monotonic() > deadline, 100)
    rows, size, truncated = [], 0, False
    try:
        cursor = conn.execute(sql)  # execute() birden fazla ifadeyi kendisi reddeder
        for row in cursor:
            size += sum(len(str(value)) for value in row)
            if len(rows) == max_rows or size > MAX_RESULT_CHARS:
                truncated = True
                break
            rows.append([_clean(value) for value in row])
    except MemoryError as error:
        raise QueryError("Sorgu bellek sınırını aştı.") from error
    except (sqlite3.Error, sqlite3.Warning) as error:
        if str(error) == "interrupted":  # "no such table: interrupted" değil
            if time.monotonic() <= deadline:  # süre dolmadı, kullanıcı Ctrl+C'ye bastı. SQLite bunu kendi hatasına çevirir
                raise KeyboardInterrupt from error
            raise QueryError(f"Sorgu {timeout} saniyelik süre sınırını aştı.") from error
        raise QueryError(str(error)) from error
    finally:
        conn.set_progress_handler(None, 0)
    return QueryResult([_clean(column[0]) for column in cursor.description], rows, truncated)


def silent_mistake(sql: str) -> str | None:
    """SQLite'ın hatasız çalıştırdığı ama sonucu kesin yanlış olan yazımlar. Düzeltme için modele geri gönderilir."""
    # Tırnak içi metinler ve yorumlar çıkarılır, geriye sorgunun iskeleti kalır.
    skeleton = re.sub(r"""("[^"]*")|('(?:[^']|'')*')|--[^\n]*|/\*.*?\*/""",
                      lambda match: '""' if match[1] else "''" if match[2] else " ", sql, flags=re.DOTALL)
    if re.search(r"\b(?:ORDER|GROUP)\s+BY\s+''(?!\s*\|)|''\s+(?:ASC|DESC)\b", skeleton, re.IGNORECASE):
        return "ORDER BY ya da GROUP BY içindeki tek tırnaklı ad sabit metindir, sıralama yapmaz. Çift tırnak kullan."
    if re.search(r"\bWHERE\s+(?:1\s*=\s*0|0|FALSE)\s*(?:;|\)|$)", skeleton, re.IGNORECASE):
        return "Sorgu yarım kalmış: WHERE koşulu hiçbir satırı seçmiyor."
    defined = re.findall(r"\b(\w+)\s*(?:\([^()]*\)\s*)?AS\s*(?:MATERIALIZED\s*)?\(\s*(?:SELECT|WITH)\b", skeleton, re.IGNORECASE)
    words = Counter(re.findall(r"\w+", skeleton.lower()))
    unused = [name for name in defined if words[name.lower()] == 1]  # yalnızca tanımlandığı yerde geçiyor
    if unused:
        return f"Sorgu yarım kalmış: WITH ile tanımlanan {', '.join(unused)} hiç kullanılmıyor."
    return None


def _clean(value):
    if isinstance(value, bytes):  # JSON'a yazılabilsin
        value = value.decode("utf-8", "replace")
    return mask_emails(value) if isinstance(value, str) else value


def mask_emails(text: str) -> str:
    """Son katman: e-posta, serbest metin sütunlarından birinde geçse bile gösterilmez."""
    return EMAIL.sub("[e-posta gizlendi]", text)
