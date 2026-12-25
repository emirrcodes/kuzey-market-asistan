#!/usr/bin/env python3
"""Göreli tarihleri ("bu yıl", "geçen ay", "dün") ölçer.

python eval/goreli_tarih.py --db dev=ecommerce_dev.db ikinci=eval/ikinci.db ucuncu=eval/ucuncu.db --out sonuc.json

Beklenen dönem ve sonuç burada, sistemden bağımsız hesaplanır. --today ile ileri bir günde sorulmuş gibi denenir.
--canli, siparişleri son sipariş bugüne denk gelecek kadar kaydırılmış geçici bir kopyada sorar (her gün sipariş alan sistem).
"""

import argparse
import json
import re
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from run_eval import MONTHS, Gold, answer_states, plain, rows_match

from asistan import prompts
from asistan.cost import cost_usd
from asistan.llm import LLM
from asistan.pipeline import Assistant, remember

COUNT = "SELECT COUNT(*) FROM tr_orders o WHERE {donem}"
CANCELLED = "SELECT COUNT(*) FROM tr_orders o WHERE status = 'cancelled' AND {donem}"
REVENUE = """SELECT ROUND(COALESCE(SUM(i.quantity * i.unit_price - i.discount_amount), 0), 2)
    FROM tr_orders o JOIN order_items i USING (order_id) WHERE status <> 'cancelled' AND {donem}"""
UNITS = "SELECT COALESCE(SUM(quantity), 0) FROM tr_orders o JOIN order_items USING (order_id) WHERE status <> 'cancelled' AND {donem}"
BEST = """SELECT p.name, SUM(i.quantity) FROM tr_orders o JOIN order_items i USING (order_id) JOIN products p USING (product_id)
    WHERE o.status <> 'cancelled' AND {donem} GROUP BY p.product_id
    HAVING SUM(i.quantity) = (SELECT MAX(adet) FROM (SELECT SUM(i.quantity) AS adet FROM tr_orders o
        JOIN order_items i USING (order_id) WHERE o.status <> 'cancelled' AND {donem} GROUP BY i.product_id))"""
MONTHLY = "SELECT ay, SUM(status = 'cancelled') FROM tr_orders o WHERE {donem} GROUP BY ay ORDER BY ay"
COUPON = "SELECT COUNT(*) FROM tr_orders o WHERE TRIM(COALESCE(coupon_code, '')) <> '' AND {donem}"

# Soru (liste ise sohbet), son sorunun dönemi, ölçüsü
QUESTIONS = [
    ("Bu yıl kaç sipariş geldi?", "bu yıl", COUNT),
    ("bu sene ciromuz ne kadar", "bu yıl", REVENUE),
    ("Bu sene şu ana kadar aylık iptal sayılarımız ne? Sipariş ayına göre eskiden yeniye yaz.", "bu yıl", MONTHLY),
    ("Bu yıl en çok satan ürün hangisi, kaç adet sattı?", "bu yıl", BEST),
    ("Bu yıl kuponla verilen kaç sipariş var? İptaller dahil.", "bu yıl", COUPON),
    ("Yılbaşından bugüne kaç sipariş geldi?", "bu yıl", COUNT),
    ("Geçen yıl kaç sipariş iptal edildi?", "geçen yıl", CANCELLED),
    ("gecen sene toplam ciro ne kadardi", "geçen yıl", REVENUE),
    ("Bu ay kaç sipariş geldi?", "bu ay", COUNT),
    ("bu ay ne kadar ciro yaptık", "bu ay", REVENUE),
    ("Geçen ay kaç sipariş verildi?", "geçen ay", COUNT),
    ("Geçen ayın cirosu ne kadar?", "geçen ay", REVENUE),
    ("geçen ay en çok hangi ürünü satmışız, kaç adet", "geçen ay", BEST),
    ("Bu çeyrekte kaç sipariş geldi?", "bu çeyrek", COUNT),
    ("Geçen çeyrekte toplam kaç adet ürün sattık?", "geçen çeyrek", UNITS),
    ("Geçen hafta pazartesiden pazara kaç sipariş geldi?", "geçen hafta", COUNT),
    ("Son 30 günde kaç sipariş verildi?", "son 30 gün", COUNT),
    ("Son 7 günün cirosu ne kadar?", "son 7 gün", REVENUE),
    ("Dün kaç sipariş geldi?", "dün", COUNT),
    ("dünkü ciro kaç tl", "dün", REVENUE),
    ("Bugün kaç sipariş geldi?", "bugün", COUNT),
    ("Bu yılın mart ayında kaç sipariş geldi?", "bu yılın martı", COUNT),
    ("geçen yılın martında ciro ne kadardı", "geçen yılın martı", REVENUE),
    (["Bu yıl kaç sipariş geldi?", "peki ciro?"], "bu yıl", REVENUE),
    (["Geçen ay kaç sipariş verildi?", "kaçı iptal olmuş?"], "geçen ay", CANCELLED),
    # Yılı söylenmeyen ay: verisi olan en son o ay
    ("Mart ayında kaç sipariş verildi?", "yılsız 3", COUNT),
    ("şubatta ciro ne kadardı", "yılsız 2", REVENUE),
    ("Haziranda en çok satan ürün hangisiydi, kaç adet sattı?", "yılsız 6", BEST),
    ("kasım ayında kaç sipariş iptal oldu", "yılsız 11", CANCELLED),
    (["Şubatta kaç sipariş geldi?", "peki martta?"], "yılsız 3", COUNT),
    # Kontrol: göreli değil, "o dönemde kayıt yok" denmemeli
    ("2025'te kaç sipariş geldi?", 2025, COUNT),
    (["2025'te kaç sipariş geldi?", "peki ciro?"], 2025, REVENUE),
]
NO_RECORD = re.compile(r"\byok|bulunm|\bhic\b|gelme(di|mis)|verilme(di|mis)|yapilma(di|mis)|satis olma|siparis olma|alinma(di|mis)")


def periods(name, day: date) -> list[tuple[date, date]]:
    """Bu gün sorulsa kastedilen ilk ve son gün. Birden fazla makul okuma varsa hepsi kabul edilir."""
    def month(year, number):  # number 0 ya da eksi olabilir: önceki yıl
        year, number = year + (number - 1) // 12, (number - 1) % 12 + 1
        return date(year, number, 1), date(year + number // 12, number % 12 + 1, 1) - timedelta(1)

    def quarter(shift):
        first = (day.month - 1) // 3 * 3 + 1 + 3 * shift
        return month(day.year, first)[0], month(day.year, first + 2)[1]

    def last(count):  # bugün dahil ya da bugünden önceki tam günler
        return [(day - timedelta(count - 1), day), (day - timedelta(count), day - timedelta(1)), (day - timedelta(count), day)]

    if isinstance(name, int):
        return [(date(name, 1, 1), date(name, 12, 31))]
    monday = day - timedelta(day.weekday())
    return {
        "bu yıl": [(date(day.year, 1, 1), day)], "geçen yıl": [(date(day.year - 1, 1, 1), date(day.year - 1, 12, 31))],
        "bu ay": [(month(day.year, day.month)[0], day)], "geçen ay": [month(day.year, day.month - 1)],
        "bu çeyrek": [(quarter(0)[0], day)], "geçen çeyrek": [quarter(-1)],
        "geçen hafta": [(monday - timedelta(7), monday - timedelta(1))],
        "son 30 gün": last(30), "son 7 gün": last(7), "dün": [(day - timedelta(1),) * 2], "bugün": [(day, day)],
        "bu yılın martı": [month(day.year, 3)], "geçen yılın martı": [month(day.year - 1, 3)],
    }[name]


def expected(name, today: date, first: date, last: date):
    """(kabul edilen dönemler, sorulan dönemde kayıt var mı, veri dönem bitmeden kesiliyor mu)"""
    if str(name).startswith("yılsız"):
        number = int(name.split()[1])
        start = date(last.year - (date(last.year, number, 1) > last - timedelta(6)), number, 1)  # veride en az bir haftası olmalı
        end = date(start.year + number // 12, number % 12 + 1, 1) - timedelta(1)
        return [(start, end)], True, end > last
    asked = periods(name, today)
    if asked[0][0] > last:  # sorulan dönem verinin tamamından sonra: alakalı bir dönem beklenir
        years_back = [periods(name, date(year, today.month, today.day)) for year in range(today.year - 1, first.year - 1, -1)]
        same_period = next(found for found in years_back if found[0][0] <= last)  # örneğin Aralık 2026 yerine Aralık 2025
        other = [period for period in periods(name, last) + same_period if period[1] >= first and period[0] <= last]
        return other, False, False
    return asked, True, asked[0][1] > last


def judge(result, golds: list, has_record: bool, cut: bool, relative: bool, follow_up: bool, today: date, last: date,
          accepted=(), ties: bool = False) -> list[str]:
    problems, (body, _, assumption) = [], result.answer.partition("Varsayım:")
    if result.action != "query":
        return [f"beklenmeyen davranış: {result.action}"]
    matched = [rows for rows in golds if rows_match(rows, result.rows, False)
               or ties and len(result.rows) == 1 and any(rows_match([row], result.rows, False) for row in rows)]  # eşit satanlar
    if not matched:
        problems.append("yanlış sonuç")
    elif not any(answer_states([row for row in rows if rows_match([row], result.rows, False)] or rows, result.answer) for rows in matched):
        problems.append("cevap metni sonuçla uyuşmuyor")
    text, zero = plain(body), all(not any(isinstance(v, (int, float)) and v for v in row) for rows in golds for row in rows)
    end = f"{last.day} {plain(MONTHS[last.month - 1])}"
    named = [start for (start, end_day), rows in zip(accepted, golds) if rows in matched and str(start.year) in body
             and (start != end_day or f"{start.day} {plain(MONTHS[start.month - 1])}" in text)]
    if not has_record and accepted and not named:  # sonuç sıfır olsa da hangi dönemi verdiği yazmalı
        problems.append("verdiği dönemi adıyla yazmadı")
    if not has_record and not follow_up and not NO_RECORD.search(text):  # sohbette bir kez söylenmesi yeter
        problems.append("sorulan dönemde kayıt olmadığını söylemedi")
    # Veri dönem bitmeden kesiliyorsa "yılın devamı veride yok" doğru bir sözdür, "hiç sipariş yok" değildir.
    if has_record and not zero and (re.search(r"\bhic\b", text) if cut else NO_RECORD.search(text)):
        problems.append("kayıt varken yok dedi")
    if (not has_record or cut) and not follow_up and end not in text and f"{last:%Y-%m-%d}" not in text:
        problems.append("verinin bittiği günü söylemedi")
    if relative and not follow_up and str(today.year) not in assumption + body:
        problems.append("hangi tarihi esas aldığını yazmadı")
    return problems


def shifted_to_today(path: str, folder: str, today: date) -> str:
    """Son siparişi bugüne denk gelen kopya. Aslına dokunulmaz."""
    copy = str(Path(folder) / Path(path).name)
    with closing(sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)) as source, closing(sqlite3.connect(copy)) as conn:
        source.backup(conn)
        last = date.fromisoformat(conn.execute("SELECT MAX(date(order_ts, '+3 hours')) FROM orders").fetchone()[0])
        conn.execute("UPDATE orders SET order_ts = datetime(order_ts, ?)", (f"+{(today - last).days} days",))
        conn.commit()
    return copy


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", nargs="+", required=True, help="ad=yol")
    parser.add_argument("--today", default=prompts.today(), help="YYYY-MM-DD")
    parser.add_argument("--canli", action="store_true", help="siparişleri bugüne kaydır")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    prompts.today, today = (lambda: args.today), date.fromisoformat(args.today)
    databases, folder = [item.split("=", 1) for item in args.db], tempfile.TemporaryDirectory()
    if args.canli:
        databases = [(name, shifted_to_today(path, folder.name, today)) for name, path in databases]

    def run(job):
        (name, path), (question, period, measure), number = job
        gold, llm, history = Gold(path), LLM(), []
        first, last = gold.rows("SELECT MIN(date(order_ts, '+3 hours')), MAX(date(order_ts, '+3 hours')) FROM orders")[0]
        first, last = date.fromisoformat(first), date.fromisoformat(last)
        assistant, turns = Assistant(path, llm), [question] if isinstance(question, str) else question
        for turn in turns:
            result = assistant.ask(turn, history)
            history = remember(history, turn, result)
        accepted, has_record, cut = expected(period, today, first, last)
        golds = [gold.rows(measure.replace("{donem}", f"date(o.order_ts, '+3 hours') BETWEEN '{a}' AND '{b}'")) for a, b in accepted]
        relative = not isinstance(period, int) and not period.startswith("yılsız")
        problems = judge(result, golds, has_record, cut and relative, relative, len(turns) > 1, today, last, accepted, measure == BEST)
        gold.conn.close()
        return {"db": name, "canli": args.canli, "bugun": str(today), "veri_sonu": str(last), "soru": " > ".join(turns), "tekrar": number,
                "sorulan_donemde_kayit": has_record, "beklenen": golds[0], "satirlar": result.rows, "cevap": result.answer,
                "sql": result.sql, "sorunlar": problems, "dolar": cost_usd(llm.model, llm.usage)}

    jobs = [(db, item, number) for number in range(1, args.runs + 1) for db in databases for item in QUESTIONS]
    with ThreadPoolExecutor(args.workers) as pool:
        records = list(pool.map(run, jobs))
    Path(args.out).write_text(json.dumps(records, ensure_ascii=False, indent=1), "utf-8")
    for record in records:
        if record["sorunlar"]:
            print(record["db"], record["bugun"], "|", record["soru"], "|", record["sorunlar"], record["beklenen"][:2], "|", record["cevap"][:400])
    print(f"{sum(not r['sorunlar'] for r in records)}/{len(records)} doğru, {sum(r['dolar'] or 0 for r in records):.2f} dolar")


if __name__ == "__main__":
    main()
