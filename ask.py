#!/usr/bin/env python3
"""Kuzey Market veritabanına Türkçe soru sorar.

Tek soru:  python ask.py --db ecommerce_dev.db --question "Mart ayında kaç sipariş verildi?"
Toplu:     python ask.py --db ecommerce_dev.db --batch questions.json --out results.json
Sohbet:    python ask.py --db ecommerce_dev.db --chat
"""

import argparse
import json
import os
import sqlite3
import sys

from asistan.cost import Meter, describe, summarize
from asistan.llm import LLM, LLMError
from asistan.output import clean, save
from asistan.pipeline import Assistant, remember


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # "ç" basamayan bir terminal programı durdurmasın
    args = parse_args()
    try:
        assistant = Assistant(args.db, LLM(), args.examples)
        if args.chat:
            from asistan.chat import ChatApp  # textual yalnızca sohbette gerekir
            app = ChatApp(assistant, args.db)
            app.run()
            return app.return_code or 0
        if args.question is not None:
            return ask_one(assistant, args.question)
        questions = load_questions(args.batch)
        prepare_output(args.out)
        return ask_batch(assistant, questions, args.out)
    except (LLMError, OSError, ValueError, sqlite3.Error) as error:
        print(clean(f"Hata: {error}"), file=sys.stderr)
        return 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Kuzey Market veritabanına Türkçe soru sorar.")
    parser.add_argument("--db", required=True, help="SQLite veritabanı dosyası")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--question", help="Tek soru")
    mode.add_argument("--batch", help="id ve question alanları olan soru listesi (JSON)")
    mode.add_argument("--chat", action="store_true", help="Sohbet ekranı")
    parser.add_argument("--out", help="Toplu çalıştırmada sonuç dosyası")
    parser.add_argument("--examples", action="store_true", help="Soruya benzeyen hazır soru-SQL örneklerini de modele göster")
    args = parser.parse_args()
    if bool(args.batch) != bool(args.out):
        parser.error("--batch ve --out birlikte kullanılır")
    if args.chat and not interactive():
        parser.error("--chat bir terminal ister. Betikten sormak için --question ya da --batch kullanın")
    for target in (args.out, backup_path(args.out), measurement_path(args.out)) if args.out else ():
        for source in (args.db, args.batch):  # girdi dosyasının üzerine sonuç yazılmasın
            if os.path.exists(target) and os.path.exists(source) and os.path.samefile(source, target):
                parser.error(f"--out girdi dosyasını gösteriyor: {source}")
    return args


def interactive() -> bool:
    """Karşıda cevap yazabilecek biri var mı? Zamanlanmış görevlerde stdin hiç olmayabilir."""
    return all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stdout))


def backup_path(out_path: str) -> str:
    return f"{out_path}.onceki"


def measurement_path(out_path: str) -> str:
    """results.json -> results.olcum.json. Süre ve maliyet ayrı dosyadadır, sonuç dosyasının biçimi değişmez."""
    return f"{os.path.splitext(out_path)[0]}.olcum.json"


def load_questions(path: str) -> list[dict]:
    with open(path, encoding="utf-8-sig") as file:
        questions = json.load(file)
    if not isinstance(questions, list) or not all(
        isinstance(item, dict) and "id" in item and isinstance(item.get("question"), str) for item in questions
    ):
        raise ValueError(f"{path}: id ve question alanları olan bir liste bekleniyordu.")
    return questions


def ask_one(assistant: Assistant, question: str) -> int:
    """Asistan geri soru sorarsa terminaldeki kullanıcı cevaplayıp sürdürebilir. Betikten çalışınca beklemez, biter."""
    history = []
    while True:
        meter = Meter(assistant.llm)
        result = assistant.ask(question, history)
        print(clean(result.answer))
        if result.sql:
            print(f"\nSQL:\n{clean(result.sql)}")
        print(f"\n{describe(meter.read())}", file=sys.stderr)
        if result.action != "clarify" or not interactive():
            return 0
        history = remember(history, question, result)
        try:
            question = input("\nYanıtınız (boş bırakırsanız biter): ").strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if not question:
            return 0


def ask_batch(assistant: Assistant, questions: list[dict], out_path: str) -> int:
    records, measurements = [], []
    save_measurements(assistant.llm.model, measurements, out_path)  # önceki koşunun ölçümü yeni sonucun yanında kalmasın
    for number, item in enumerate(questions, start=1):
        record = {"id": item["id"], "question": item["question"], "sql": None, "rows": None}
        meter = Meter(assistant.llm)
        try:
            result = assistant.ask(item["question"])
            record |= {"sql": result.sql, "rows": result.rows, "answer": result.answer}
        except Exception as error:  # tek sorunun hatası diğerlerini durdurmaz
            record["answer"] = f"Bu soru cevaplanamadı: {error}"
        records.append(record)
        measurements.append({"id": item["id"], **meter.read()})
        save(records, out_path)  # yarıda kalırsa biten sorular kaybolmaz
        save_measurements(assistant.llm.model, measurements, out_path)
        print(f"[{number}/{len(questions)}] {item['id']}", file=sys.stderr)
    return 0


def save_measurements(model: str, measurements: list[dict], out_path: str) -> None:
    try:
        save({"model": model, "summary": summarize(measurements), "questions": measurements}, measurement_path(out_path))
    except OSError as error:  # ölçüm yan üründür, yazılamaması soruları durdurmaz
        print(f"Ölçüm dosyası yazılamadı: {error}", file=sys.stderr)


def prepare_output(path: str) -> None:
    """Yazılamayan bir yol, ilk soruya para harcanmadan anlaşılır. Önceki sonuç dosyası silinmez, saklanır."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if os.path.isfile(path) and os.path.getsize(path) > 2:  # başlamadan kesilmiş koşunun boş listesi değilse
        os.replace(path, backup_path(path))
    save([], path)


if __name__ == "__main__":
    sys.exit(main())
