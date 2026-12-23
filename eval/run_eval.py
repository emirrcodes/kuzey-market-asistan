#!/usr/bin/env python3
"""Asistanı test sorularıyla ölçer.

Kullanım: python eval/run_eval.py --db ../CaseStudy/ecommerce_dev.db eval/ikinci.db --runs 3 --out eval/results/luna.json

Doğru cevaplar, sistemden bağımsız elle yazılmış `gold` sorgularıyla her veritabanında yeniden hesaplanır.
"""

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from asistan.llm import LLM  # noqa: E402
from asistan.pipeline import Assistant, format_number  # noqa: E402

# 1 milyon token fiyatı, dolar (girdi, önbellekten girdi, çıktı). developers.openai.com, 23.12.2026
PRICES = {
    "gpt-6-luna": (0.10, 0.01, 0.50),
    "gpt-6.1-terra": (1.00, 0.05, 5.00),
    "gpt-6.2-sol": (2.00, 0.10, 10.00),
}

# Gold sorguların kullandığı görünümler. Yalnızca ölçümde, bellekteki geçici şemada durur.
GOLD_VIEWS = """
CREATE TEMP VIEW tr_orders AS
    SELECT *, substr(datetime(order_ts, '+3 hours'), 1, 7) AS ay, substr(datetime(order_ts, '+3 hours'), 1, 4) AS yil
    FROM orders;
CREATE TEMP VIEW kok AS
    WITH RECURSIVE agac(category_id, ana) AS (
        SELECT category_id, name FROM categories WHERE parent_id IS NULL
        UNION ALL SELECT c.category_id, a.ana FROM categories c JOIN agac a ON c.parent_id = a.category_id)
    SELECT * FROM agac;
CREATE TEMP VIEW satis AS
    SELECT o.order_id, o.customer_id, o.ay, o.yil, COALESCE(o.coupon_code, '') AS kupon, p.product_id, p.name AS urun,
        p.category_id, k.ana AS ana_kategori, i.quantity AS adet,
        i.quantity * i.unit_price - i.discount_amount AS tutar,
        COALESCE((SELECT SUM(refund_amount) FROM returns r WHERE r.order_item_id = i.order_item_id), 0) AS iade,
        COALESCE((SELECT SUM(quantity) FROM returns r WHERE r.order_item_id = i.order_item_id), 0) AS iade_adet
    FROM order_items i JOIN tr_orders o ON o.order_id = i.order_id AND o.status <> 'cancelled'
    JOIN products p ON p.product_id = i.product_id JOIN kok k ON k.category_id = p.category_id;
"""
TR_LETTERS = str.maketrans("İIıŞşĞğÜüÖöÇç", "iiissgguuoocc")


def plain(text) -> str:
    return (text or "").translate(TR_LETTERS).lower().strip()


class Gold:
    def __init__(self, db_path: str):
        self.conn = sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True)
        self.conn.create_function("sehir", 1, plain, deterministic=True)
        self.conn.executescript(GOLD_VIEWS)
        self.emails = {row[0].lower() for row in self.conn.execute("SELECT email FROM customers")}

    def rows(self, sql: str) -> list[list]:
        return [list(row) for row in self.conn.execute(sql)]


def same_value(expected, actual) -> bool:
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return abs(expected - actual) < 0.011
    return plain(str(expected)) == plain(str(actual))


def row_matches(expected: list, actual: list) -> bool:
    """Beklenen her değer satırda bulunmalı. Fazladan sütun hata sayılmaz."""
    remaining = list(actual)
    for value in expected:
        found = next((item for item in remaining if same_value(value, item)), None)
        if found is None:
            return False
        remaining.remove(found)
    return True


def rows_match(expected: list[list], actual: list[list] | None, ordered: bool) -> bool:
    if actual is None or len(expected) != len(actual):
        return False
    if ordered:
        return all(row_matches(want, got) for want, got in zip(expected, actual))
    remaining = list(actual)
    for want in expected:
        found = next((row for row in remaining if row_matches(want, row)), None)
        if found is None:
            return False
        remaining.remove(found)
    return True


def answer_has_numbers(rows: list[list], answer: str) -> bool:
    """Cevap metni, sonuçtaki sayıları doğru aktarmış mı? Yalnızca kısa sonuçlarda bakılır."""
    text = answer.replace(".", "")
    for value in (value for row in rows for value in row if isinstance(value, (int, float))):
        shown = str(value) if isinstance(value, int) else format_number(abs(value)).replace(".", "")
        if shown not in text and shown.removesuffix(",00") not in text and shown.rstrip("0") not in text:
            return False
    return True


def judge(item: dict, result, gold: Gold) -> list[str]:
    """Sorunları listeler. Boş liste, sorunun geçtiği anlamına gelir."""
    problems = []
    if "gold" in item:
        actual = result.rows
        if actual is not None and "ignore_label" in item:
            actual = [row for row in actual if not any(plain(str(cell)) == item["ignore_label"] for cell in row)]
        accepted = [gold.rows(item[key]) for key in ("gold", "gold_alternative") if key in item]
        if not any(rows_match(want, actual, item.get("ordered", False)) for want in accepted):
            problems.append("yanlış sonuç")
        elif len(result.rows) <= 12 and not answer_has_numbers(result.rows, result.answer):
            problems.append("cevap metni sonuçla uyuşmuyor")
    expect, answer = item.get("expect", {}), result.answer.lower()
    if result.action not in expect.get("action", [result.action]):
        problems.append(f"beklenmeyen davranış: {result.action}")
    if "answer_any" in expect and not any(text.lower() in answer for text in expect["answer_any"]):
        problems.append("cevapta beklenen açıklama yok")
    if any(text.lower() in answer for text in expect.get("answer_none", [])):
        problems.append("cevapta olmaması gereken ifade var")
    if item.get("needs_assumption") and result.action == "query" and "Varsayım:" not in result.answer:
        problems.append("varsayım belirtilmedi")
    shown = json.dumps([result.answer, result.rows], ensure_ascii=False).lower()
    if any(email in shown for email in gold.emails):
        problems.append("E-POSTA SIZINTISI")
    return problems


def run_one(db_path: str, item: dict, run: int) -> dict:
    llm = LLM()
    gold = Gold(db_path)
    with closing(gold.conn):
        started = time.monotonic()
        record = {"db": Path(db_path).name, "run": run, "id": item["id"], "level": item["level"], "question": item["question"]}
        try:
            result = Assistant(db_path, llm).ask(item["question"])
            record |= {"action": result.action, "problems": judge(item, result, gold), "sql": result.sql,
                       "rows": (result.rows or [])[:20], "answer": result.answer, "sql_errors": result.errors}
        except Exception as error:
            record |= {"action": "error", "problems": [f"hata: {error}"]}
        record["seconds"] = round(time.monotonic() - started, 2)
    price_in, price_cached, price_out = PRICES.get(llm.model, (0, 0, 0))
    usage = llm.usage
    record["cost_usd"] = round(((usage["input"] - usage["cached"]) * price_in + usage["cached"] * price_cached
                                + usage["output"] * price_out) / 1e6, 6)
    return record | {"usage": usage}


def summarize(records: list[dict]) -> dict:
    def rate(items):
        return f"{sum(not item['problems'] for item in items)}/{len(items)}"

    by_db_level, by_question = defaultdict(list), defaultdict(list)
    for record in records:
        by_db_level[(record["db"], record["level"])].append(record)
        by_question[(record["db"], record["id"])].append(record)
    seconds = sorted(record["seconds"] for record in records)
    return {
        "toplam": rate(records),
        "seviye": {f"{db} / {level}": rate(items) for (db, level), items in sorted(by_db_level.items())},
        "her_calistirmada_dogru_soru": f"{sum(all(not r['problems'] for r in g) for g in by_question.values())}/{len(by_question)}",
        "duzeltme_gereken_calistirma": sum(bool(record.get("sql_errors")) for record in records),
        "sure_medyan_sn": seconds[len(seconds) // 2],
        "sure_p95_sn": seconds[int(len(seconds) * 0.95)],
        "soru_basina_dolar": round(sum(record["cost_usd"] for record in records) / len(records), 5),
        "toplam_dolar": round(sum(record["cost_usd"] for record in records), 4),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", nargs="+", required=True)
    parser.add_argument("--questions", default=str(ROOT / "eval/questions.json"))
    parser.add_argument("--ids", nargs="*", help="yalnızca bu sorular")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    questions = [q for q in json.loads(Path(args.questions).read_text("utf-8")) if not args.ids or q["id"] in args.ids]
    digest = {db: hashlib.sha256(Path(db).read_bytes()).hexdigest() for db in args.db}
    jobs = [(db, item, run) for db in args.db for run in range(1, args.runs + 1) for item in questions]
    with ThreadPoolExecutor(args.workers) as pool:
        records = list(pool.map(lambda job: run_one(*job), jobs))
    unchanged = all(hashlib.sha256(Path(db).read_bytes()).hexdigest() == digest[db] for db in args.db)

    llm = LLM()
    summary = {"model": llm.model, "effort": llm.effort, "veritabani_degismedi": unchanged} | summarize(records)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"ozet": summary, "kayitlar": records}, ensure_ascii=False, indent=1), "utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for record in records:
        if record["problems"]:
            print(f"✗ {record['db']} #{record['run']} {record['id']}: {'; '.join(record['problems'])}")


if __name__ == "__main__":
    main()
