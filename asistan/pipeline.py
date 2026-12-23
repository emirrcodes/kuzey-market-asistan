"""Akış: soru -> plan (SQL, netleştirme ya da ret) -> güvenli çalıştırma -> Türkçe cevap."""

import json
import re
import sqlite3
from dataclasses import dataclass, field

from .catalog import read_catalog
from .database import QueryError, QueryResult, mask_emails, open_guarded, run_select
from .llm import LLMError
from .prompts import ANSWER_SCHEMA, PLAN_SCHEMA, REPAIR_PROMPT, answer_messages, plan_messages

MAX_ATTEMPTS = 3  # ilk sorgu + en fazla 2 düzeltme
MAX_ROWS_IN_PROMPT = 50
MAX_CHECKED_ROWS = 15  # daha uzun listeleri cevap zaten özetler


@dataclass
class Result:
    answer: str
    action: str
    sql: str | None = None
    rows: list[list] | None = None
    errors: list[str] = field(default_factory=list)  # başarısız denemelerin hataları


class Assistant:
    def __init__(self, db_path: str, llm):
        self.llm = llm
        self.catalog = read_catalog(db_path)
        self.conn = open_guarded(db_path)

    def ask(self, question: str) -> Result:
        messages = plan_messages(self.catalog, question, sqlite3.sqlite_version)
        errors = []
        for _ in range(MAX_ATTEMPTS):
            plan = self.llm.complete(messages, PLAN_SCHEMA)
            if plan["action"] != "query":
                message = plan["message"] or "Bu soruyu cevaplayamıyorum."
                return Result(mask_emails(message), plan["action"], errors=errors)
            sql = (plan["sql"] or "").strip()
            try:
                result = run_select(self.conn, sql)
            except QueryError as error:
                errors.append(str(error))
                messages += [
                    {"role": "assistant", "content": json.dumps(plan, ensure_ascii=False)},
                    {"role": "user", "content": REPAIR_PROMPT.format(error=error)},
                ]
                continue
            return Result(self._answer(question, result, plan["assumptions"]), "query", sql, result.rows, errors)
        return Result(
            f"Bu soru için çalışan bir sorgu üretemedim ({MAX_ATTEMPTS} deneme). Soruyu farklı ifade edebilir misiniz?",
            "failed", errors=errors)

    def _answer(self, question: str, result: QueryResult, assumptions: list[str]) -> str:
        try:
            text = self._explain(question, result)
        except LLMError:  # sonuç elde, yalnızca anlatım başarısız: sonucu kaybetme
            text = None
        if text is None or not numbers_match(result, text):
            text = plain_answer(result)
        # Varsayım ve sınır notları modelin inisiyatifine bırakılmaz, kod ekler.
        parts = [text]
        if result.truncated:
            parts.append(f"Not: Sonuç çok uzun, yalnızca ilk {len(result.rows)} satır alındı.")
        if assumptions:
            parts.append("Varsayım: " + " ".join(assumptions))
        return mask_emails("\n".join(parts))

    def _explain(self, question: str, result: QueryResult) -> str:
        content = {
            "soru": question,
            "sutunlar": result.columns,
            "satirlar": [[format_number(value) for value in row] for row in result.rows[:MAX_ROWS_IN_PROMPT]],
            "satir_sayisi": len(result.rows),
            "kesildi": result.truncated,
        }
        messages = answer_messages(self.catalog, json.dumps(content, ensure_ascii=False))
        return self.llm.complete(messages, ANSWER_SCHEMA)["answer"].strip()


def numbers_match(result: QueryResult, text: str) -> bool:
    """Kısa sonuçlardaki her sayı cevapta geçiyor mu? Model yanlış sayı yazdıysa cevap kullanılmaz."""
    if len(result.rows) > MAX_CHECKED_ROWS:
        return True
    written = {float(number.replace(".", "").replace(",", ".")) for number in re.findall(r"\d[\d.]*(?:,\d+)?", text)}
    # Sıfır aranmaz: "kayıt bulunamadı" da doğru bir anlatımdır.
    needed = {abs(value) for row in result.rows for value in row if isinstance(value, (int, float)) and value}
    return all(any(abs(value - number) < 0.005 for number in written) for value in needed)


def plain_answer(result: QueryResult) -> str:
    """Modele güvenilemediğinde sonucu olduğu gibi yazar."""
    if not result.rows:
        return "Bu koşula uyan kayıt bulunamadı."
    lines = [", ".join(f"{name}: {'yok' if value is None else format_number(value)}"
                       for name, value in zip(result.columns, row)) for row in result.rows[:MAX_CHECKED_ROWS]]
    if len(result.rows) > MAX_CHECKED_ROWS:
        lines.append(f"... (gösterilen satır: {MAX_CHECKED_ROWS} / {len(result.rows)})")
    return "\n".join(lines)


def format_number(value):
    """Ondalıklı sayıları Türkçe biçime çevirir: 1234.5 -> '1.234,50'.

    Biçimi kod verdiği için model sayıyı yeniden yazarken hata yapmaz.
    """
    if not isinstance(value, float):
        return value
    return f"{value:,.2f}".translate(str.maketrans(",.", ".,"))
