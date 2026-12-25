"""Verilen veritabanındaki gerçek değerleri çalışma anında okur.

Şehir, kategori, ürün adı ya da tarih gibi hiçbir değer koda yazılmaz.
Böylece aynı şemalı başka bir veritabanında da doğru değerler kullanılır.
"""

import json
import unicodedata
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass

from .database import mask_emails, open_readonly

MAX_VALUE_LENGTH = 80  # daha uzun metinler ad değildir, modele gitmez
MAX_LIST_LENGTH = 12_000  # karakter. Bir sütun bunu aşarsa listesi modele verilmez


@dataclass
class Catalog:
    values: str  # her satırda bir sütun: "ad": [değerler]
    first_order: str
    last_order: str
    main_year: str  # siparişlerin çoğunun ait olduğu yıl
    week_before_last: str  # yılsız "ocak ayında" sorusunda tek günlük ocak alınmasın diye
    last_event: str  # iadeler ve üyelikler son siparişten sonra da sürebilir


def read_catalog(db_path: str) -> Catalog:
    with closing(open_readonly(db_path)) as conn:
        def distinct(table, column):
            return [row[0] for row in conn.execute(
                f"SELECT {column} FROM {table} WHERE length({column}) <= {MAX_VALUE_LENGTH} "
                f"GROUP BY {column} ORDER BY COUNT(*) DESC, {column}")]

        categories = [list(row) for row in conn.execute(
            f"SELECT category_id, name, parent_id FROM categories WHERE length(name) <= {MAX_VALUE_LENGTH}")]
        values = {
            "categories [category_id, name, parent_id]": categories,
            "customers.city yazımları": group_spellings(distinct("customers", "city")),
            "orders.status": distinct("orders", "status"),
            "orders.coupon_code": distinct("orders", "coupon_code"),
            "returns.reason": distinct("returns", "reason"),
            "products.name": distinct("products", "name"),
        }
        first, last, week_before = conn.execute(
            "SELECT MIN(datetime(order_ts, '+3 hours')), MAX(datetime(order_ts, '+3 hours')), "
            "date(MAX(datetime(order_ts, '+3 hours')), '-6 days') FROM orders").fetchone()
        event = conn.execute(
            "SELECT MAX(gun) FROM (SELECT date(MAX(datetime(order_ts, '+3 hours'))) AS gun FROM orders "
            "UNION ALL SELECT MAX(return_date) FROM returns UNION ALL SELECT MAX(signup_date) FROM customers)").fetchone()[0]
        year = conn.execute(
            "SELECT strftime('%Y', order_ts, '+3 hours') FROM orders GROUP BY 1 ORDER BY COUNT(*) DESC LIMIT 1").fetchone()
    lines = [f'"{name}": {_to_json(items)}' for name, items in values.items()]
    return Catalog(mask_emails("\n".join(lines)), first or "yok", last or "yok",
                   year[0] if year else "yok", week_before or "yok", event or "yok")


def _to_json(items) -> str:
    text = json.dumps(items, ensure_ascii=False)
    return text if len(text) <= MAX_LIST_LENGTH else '"çok fazla değer var, LIKE ile ara"'


def group_spellings(cities: list[str]) -> dict[str, list[str]]:
    """' İstanbul', 'ISTANBUL' ve 'istanbul' gibi yazımları tek şehir altında toplar.

    SQLite'ın lower() fonksiyonu Türkçe harfleri çevirmediği için eşleştirme burada
    yapılır, SQL'e yalnızca gerçek yazımların listesi girer.
    """
    groups = defaultdict(list)
    for city in cities:
        groups[fold(city)].append(city)
    return {_display_name(spellings): spellings for key, spellings in groups.items() if key}


def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.strip().replace("ı", "i"))
    return "".join(char for char in decomposed if not unicodedata.combining(char)).lower()


def _display_name(spellings: list[str]) -> str:
    """Türkçe harfi en çok olan, baş harfi büyük yazımı seçer: 'Eskişehir', 'İzmir'."""
    def score(name):
        return (name[1:] == name[1:].lower(), name[:1].isupper(), sum(not char.isascii() for char in name))
    return max((name.strip() for name in spellings), key=score)
