#!/usr/bin/env python3
"""Kuzey Market veritabanına Türkçe soru sorar.

Tek soru:  python ask.py --db ecommerce_dev.db --question "Mart ayında kaç sipariş verildi?"
Toplu:     python ask.py --db ecommerce_dev.db --batch questions.json --out results.json
"""

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile

from asistan.llm import LLM, LLMError
from asistan.pipeline import Assistant


def main() -> int:
    args = parse_args()
    try:
        assistant = Assistant(args.db, LLM())
        questions = load_questions(args.batch) if args.batch else None
        if args.out:
            prepare_output(args.out)
    except (LLMError, OSError, ValueError, sqlite3.Error) as error:
        print(f"Hata: {error}", file=sys.stderr)
        return 1
    if questions is None:
        return ask_one(assistant, args.question)
    return ask_batch(assistant, questions, args.out)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Kuzey Market veritabanına Türkçe soru sorar.")
    parser.add_argument("--db", required=True, help="SQLite veritabanı dosyası")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--question", help="Tek soru")
    mode.add_argument("--batch", help="id ve question alanları olan soru listesi (JSON)")
    parser.add_argument("--out", help="Toplu çalıştırmada sonuç dosyası")
    args = parser.parse_args()
    if bool(args.batch) != bool(args.out):
        parser.error("--batch ve --out birlikte kullanılır")
    if args.out and os.path.exists(args.out):
        for source in (args.db, args.batch):  # girdi dosyasının üzerine sonuç yazılmasın
            if os.path.exists(source) and os.path.samefile(source, args.out):
                parser.error(f"--out girdi dosyasını gösteriyor: {source}")
    return args


def load_questions(path: str) -> list[dict]:
    with open(path, encoding="utf-8-sig") as file:
        questions = json.load(file)
    if not isinstance(questions, list) or not all(
        isinstance(item, dict) and "id" in item and isinstance(item.get("question"), str) for item in questions
    ):
        raise ValueError(f"{path}: id ve question alanları olan bir liste bekleniyordu.")
    return questions


def ask_one(assistant: Assistant, question: str) -> int:
    try:
        result = assistant.ask(question)
    except LLMError as error:
        print(f"Hata: {error}", file=sys.stderr)
        return 1
    print(result.answer)
    if result.sql:
        print(f"\nSQL:\n{result.sql}")
    return 0


def ask_batch(assistant: Assistant, questions: list[dict], out_path: str) -> int:
    records = []
    for number, item in enumerate(questions, start=1):
        record = {"id": item["id"], "question": item["question"], "sql": None, "rows": None}
        try:
            result = assistant.ask(item["question"])
            record |= {"sql": result.sql, "rows": result.rows, "answer": result.answer}
        except Exception as error:  # tek sorunun hatası diğerlerini durdurmaz
            record["answer"] = f"Bu soru cevaplanamadı: {error}"
        records.append(record)
        save(records, out_path)  # yarıda kalırsa biten sorular kaybolmaz
        print(f"[{number}/{len(questions)}] {item['id']}", file=sys.stderr)
    return 0


def prepare_output(path: str) -> None:
    """Yazılamayan bir yol, ilk soruya para harcanmadan anlaşılır. Önceki sonuç dosyası silinmez, saklanır."""
    if os.path.exists(path) and os.path.getsize(path) > 2:  # başlamadan kesilmiş koşunun boş listesi değilse
        shutil.copyfile(path, f"{path}.onceki")
    save([], path)


def save(records: list[dict], path: str) -> None:
    """Önce geçici dosyaya yazar, böylece yarım kalan yazma eski sonucu bozmaz."""
    folder = os.path.dirname(os.path.abspath(path))
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=folder, suffix=".tmp", delete=False) as file:
        json.dump(records, file, ensure_ascii=False, indent=2)
    os.chmod(file.name, 0o644)  # geçici dosyalar yalnızca sahibine açıktır
    os.replace(file.name, path)


if __name__ == "__main__":
    sys.exit(main())
