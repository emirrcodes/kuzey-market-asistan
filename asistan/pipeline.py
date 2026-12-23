"""Akış: soru -> plan (SQL, netleştirme ya da ret) -> güvenli çalıştırma -> Türkçe cevap."""

import json
import sqlite3
from dataclasses import dataclass, field

from .catalog import read_catalog
from .database import QueryError, QueryResult, mask_emails, open_guarded, run_select
from .prompts import ANSWER_SCHEMA, PLAN_SCHEMA, REPAIR_PROMPT, answer_prompt, plan_prompt

MAX_ATTEMPTS = 3  # ilk sorgu + en fazla 2 düzeltme
MAX_ROWS_IN_PROMPT = 50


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
        messages = [
            {"role": "system", "content": plan_prompt(self.catalog, sqlite3.sqlite_version)},
            {"role": "user", "content": question},
        ]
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
            answer = self._explain(question, result, plan["assumptions"])
            return Result(answer, "query", sql, result.rows, errors)
        return Result(
            f"Bu soru için çalışan bir sorgu üretemedim ({MAX_ATTEMPTS} deneme). Soruyu farklı ifade edebilir misiniz?",
            "failed", errors=errors)

    def _explain(self, question: str, result: QueryResult, assumptions: list[str]) -> str:
        content = {
            "soru": question,
            "sutunlar": result.columns,
            "satirlar": [[format_number(value) for value in row] for row in result.rows[:MAX_ROWS_IN_PROMPT]],
            "toplam_satir": len(result.rows),
        }
        reply = self.llm.complete([
            {"role": "system", "content": answer_prompt(self.catalog)},
            {"role": "user", "content": json.dumps(content, ensure_ascii=False)},
        ], ANSWER_SCHEMA)
        # Varsayım ve sınır notları modelin inisiyatifine bırakılmaz, kod ekler.
        parts = [reply["answer"].strip()]
        if result.truncated:
            parts.append(f"Not: Sonuç uzun olduğu için yalnızca ilk {len(result.rows)} satır alındı.")
        if assumptions:
            parts.append("Varsayım: " + " ".join(assumptions))
        return mask_emails("\n".join(parts))


def format_number(value):
    """Ondalıklı sayıları Türkçe biçime çevirir: 7658155.47 -> '7.658.155,47'.

    Biçimi kod verdiği için model sayıyı yeniden yazarken hata yapmaz.
    """
    if not isinstance(value, float):
        return value
    return f"{value:,.2f}".translate(str.maketrans(",.", ".,"))
