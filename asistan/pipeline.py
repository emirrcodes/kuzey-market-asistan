"""Akış: soru -> plan (SQL, netleştirme ya da ret) -> güvenli çalıştırma -> Türkçe cevap."""

import json
import re
import sqlite3
from dataclasses import dataclass, field

from .catalog import read_catalog
from .database import QueryError, QueryResult, mask_emails, open_guarded, run_select
from .examples import ExamplePool
from .llm import LLMError
from .prompts import ANSWER_SCHEMA, PLAN_SCHEMA, REPAIR_PROMPT, answer_messages, plan_messages

MAX_ATTEMPTS = 3  # ilk sorgu + en fazla 2 düzeltme
MAX_ROWS_IN_PROMPT = 50
MAX_CHECKED_ROWS = 15  # daha uzun listeleri cevap zaten özetler
# Sıfırın sözle anlatımı. "bulunamadı" ve "bulunmuyor" sayılır, "bulundu" ve "bulunmaktadır" sayılmaz.
ZERO_WORDS = re.compile(r"\byok|bulunam|bulunmuyor|bulunma(?!k)|\bhiç|sıfır|mevcut değil")


@dataclass
class Result:
    answer: str
    action: str
    sql: str | None = None
    rows: list[list] | None = None
    columns: list[str] | None = None
    errors: list[str] = field(default_factory=list)  # başarısız denemelerin hataları


class Assistant:
    def __init__(self, db_path: str, llm, use_examples: bool = False):
        self.llm = llm
        self.pool = ExamplePool() if use_examples else None
        self.catalog = read_catalog(db_path)
        self.conn = open_guarded(db_path)

    def ask(self, question: str, history: list[dict] | None = None, on_step=lambda step: None) -> Result:
        """history: aynı konuşmanın önceki mesajları, `remember` ile biriktirilir. on_step: ekranda gösterilecek aşama."""
        history = history or []
        question = mask_emails(question)  # kullanıcının yazdığı adres de modele gitmez
        examples = []
        if self.pool:  # "peki nisan?" tek başına bir şeye benzemez, bu yüzden önceki soruyla birlikte aranır
            previous = [message["content"] for message in history if message["role"] == "user"][-1:]
            examples = [example for _, example in self.pool.similar(" ".join([*previous, question]))]
        messages = plan_messages(self.catalog, question, sqlite3.sqlite_version, history, examples)
        errors = []
        for attempt in range(MAX_ATTEMPTS):
            on_step("Sorgu düzeltiliyor" if attempt else "Sorgu yazılıyor")
            plan = self.llm.complete(messages, PLAN_SCHEMA)
            if plan["action"] != "query":
                message = plan["message"] or "Bu soruyu cevaplayamıyorum."
                return Result(mask_emails(message), plan["action"], errors=errors)
            sql = (plan["sql"] or "").strip()
            on_step("Sorgu çalışıyor")
            try:
                result = run_select(self.conn, sql)
            except QueryError as error:
                errors.append(str(error))
                messages += [
                    {"role": "assistant", "content": json.dumps(plan, ensure_ascii=False)},
                    {"role": "user", "content": REPAIR_PROMPT.format(error=error)},
                ]
                continue
            on_step("Cevap yazılıyor")
            return Result(self._answer(question, sql, result, plan, history), "query", sql, result.rows, result.columns, errors)
        return Result(
            f"Bu soru için çalışan bir sorgu üretemedim ({MAX_ATTEMPTS} deneme). Soruyu farklı ifade edebilir misiniz?",
            "failed", errors=errors)

    def _answer(self, question: str, sql: str, result: QueryResult, plan: dict, history: list[dict]) -> str:
        assumptions, note = plan["assumptions"], plan["message"]
        try:
            text = self._explain(question, sql, result, plan, history)
        except LLMError:  # sonuç elde, yalnızca anlatım başarısız: sonucu kaybetme
            text = None
        if text is None or not numbers_match(result, text):
            text = plain_answer(result)
        # Varsayım, eksik veri ve sınır notları modelin inisiyatifine bırakılmaz, kod ekler.
        parts = [note, text] if note else [text]
        if result.truncated:
            parts.append(f"Not: Sonuç çok uzun, yalnızca ilk {len(result.rows)} satır alındı.")
        if assumptions:
            parts.append("Varsayım: " + " ".join(assumptions))
        return mask_emails("\n".join(parts))

    def _explain(self, question: str, sql: str, result: QueryResult, plan: dict, history: list[dict]) -> str:
        content = {
            "soru": question,
            "sql": sql,
            "varsayimlar": plan["assumptions"],
            "not": plan["message"],
            "sutunlar": result.columns,
            "satirlar": [[format_number(value) for value in row] for row in result.rows[:MAX_ROWS_IN_PROMPT]],
            "satir_sayisi": len(result.rows),
            "kesildi": result.truncated,
        }
        if history:  # "ciroya göre" gibi kısa bir yanıt tek başına anlaşılmaz
            content["onceki_konusma"] = history
        if not plan["message"] and not any(value for row in result.rows for value in row):  # boş ya da sıfır: dönem veri dışında olabilir
            content["siparis_araligi"] = f"{self.catalog.first_order[:10]} - {self.catalog.last_order[:10]}"
        reply = self.llm.complete(answer_messages(json.dumps(content, ensure_ascii=False)), ANSWER_SCHEMA)
        text = reply.get("answer")
        if not isinstance(text, str) or not text.strip():
            raise LLMError("Model boş cevap döndürdü.")
        return text.strip()


def remember(history: list[dict], question: str, result: Result) -> list[dict]:
    """Konuşma geçmişini bir tur uzatır. Geçmiş bizde durur ve her soruda eksiksiz gönderilir.

    SQL de eklenir: "peki nisan?" denince model önceki sorguyu tahmin etmez, görüp değiştirir.
    """
    answer = f"{result.answer}\n\nÇalıştırılan SQL:\n{result.sql}" if result.sql else result.answer
    return [*history, {"role": "user", "content": f"Soru: {mask_emails(question)}"}, {"role": "assistant", "content": answer}]


def numbers_match(result: QueryResult, text: str) -> bool:
    """Kısa sonuçlardaki her sayı cevapta geçiyor mu? Model yanlış sayı yazdıysa cevap kullanılmaz."""
    if len(result.rows) > MAX_CHECKED_ROWS:
        return True
    written = {float(number.replace(".", "").replace(",", ".")) for number in re.findall(r"\d[\d.]*(?:,\d+)?", text)}
    values = [value for row in result.rows for value in row if isinstance(value, (int, float))]
    if 0 in values and ZERO_WORDS.search(text.lower()):
        written.add(0.0)  # "kayıt bulunamadı" da doğru bir anlatımdır
    if min(values, default=0) < 0 and not re.search(r"[-−]\s?%?\d|azal|düş|geril", text.lower()):
        return False
    return all(any(abs(abs(value) - number) < 0.005 for number in written) for value in values)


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
