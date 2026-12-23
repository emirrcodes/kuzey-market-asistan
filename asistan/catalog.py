"""Modele verilecek bağlamı, verilen veritabanından çalışma anında okur.

Şehir, kategori, ürün adı ya da tarih gibi hiçbir değer koda yazılmaz.
Böylece aynı şemalı başka bir veritabanında da doğru değerler kullanılır.
"""

import json
import unicodedata
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass

from .database import mask_emails, open_readonly

MAX_PRODUCT_NAMES = 300
MAX_VALUE_LENGTH = 80


@dataclass
class Catalog:
    schema: str
    values: str  # JSON: kategoriler, şehir yazımları, ürün adları...
    first_order: str
    last_order: str
    main_year: str  # siparişlerin çoğunun ait olduğu yıl


def read_catalog(db_path: str) -> Catalog:
    with closing(open_readonly(db_path)) as conn:
        def column(sql):
            return [row[0] for row in conn.execute(sql)]

        schema = "\n".join(column("SELECT sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"))
        products = column("SELECT DISTINCT name FROM products ORDER BY name")
        values = {
            "categories (category_id, name, parent_id)": [list(row) for row in conn.execute(
                "SELECT category_id, name, parent_id FROM categories ORDER BY category_id")],
            "customers.city yazımları": group_spellings(
                column("SELECT city FROM customers WHERE city IS NOT NULL GROUP BY city ORDER BY COUNT(*) DESC, city")),
            "orders.status": column("SELECT DISTINCT status FROM orders ORDER BY 1"),
            "orders.coupon_code": column("SELECT DISTINCT coupon_code FROM orders ORDER BY 1"),
            "returns.reason": column("SELECT DISTINCT reason FROM returns ORDER BY 1"),
            "products.name": products if len(products) <= MAX_PRODUCT_NAMES else "çok fazla, LIKE ile ara",
        }
        first, last = conn.execute(
            "SELECT datetime(MIN(order_ts), '+3 hours'), datetime(MAX(order_ts), '+3 hours') FROM orders").fetchone()
        years = column("SELECT strftime('%Y', order_ts, '+3 hours') FROM orders GROUP BY 1 ORDER BY COUNT(*) DESC")
    return Catalog(schema, mask_emails(_compact_json(values)), first, last, years[0] if years else "")


def group_spellings(cities: list[str]) -> dict[str, list[str]]:
    """' İstanbul', 'ISTANBUL' ve 'istanbul' gibi yazımları tek şehir altında toplar.

    SQLite'ın lower() fonksiyonu Türkçe harfleri çevirmediği için eşleştirme burada
    yapılır, SQL'e yalnızca gerçek yazımların listesi girer.
    """
    groups = defaultdict(list)
    for city in cities:
        groups[_fold(city)].append(city)
    return {_display_name(spellings): spellings for key, spellings in groups.items() if key}


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.strip().replace("ı", "i"))
    return "".join(char for char in decomposed if not unicodedata.combining(char)).lower()


def _display_name(spellings: list[str]) -> str:
    """Türkçe harfi en çok olan, baş harfi büyük yazımı seçer: 'Eskişehir', 'İzmir'."""
    def score(name):
        return (name[1:] == name[1:].lower(), name[:1].isupper(), sum(not char.isascii() for char in name))
    return max((name.strip() for name in spellings), key=score)


def _compact_json(values: dict) -> str:
    """Çok uzun metinler atlanır: değer listesi, veriye gömülü talimat taşımaya uygun bir yer olmasın."""
    def keep(item):
        if isinstance(item, dict):
            return {key: keep(value) for key, value in item.items()}
        if isinstance(item, list):
            return [keep(value) for value in item if not (isinstance(value, str) and len(value) > MAX_VALUE_LENGTH)]
        return item
    lines = [f"{json.dumps(key, ensure_ascii=False)}: {json.dumps(keep(value), ensure_ascii=False)}"
             for key, value in values.items()]
    return "\n".join(lines)
