"""Akış: model yerine sırayla hazır yanıt veren sahte bir istemci kullanılır, API çağrılmaz."""

import json
import subprocess
import sys
from pathlib import Path

import ask
from asistan.catalog import group_spellings, read_catalog
from asistan.llm import LLMError
from asistan.pipeline import MAX_ATTEMPTS, Assistant, format_number


class FakeLLM:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete(self, messages, schema):
        self.calls.append(list(messages))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def query(sql, assumptions=()):
    return {"action": "query", "sql": sql, "assumptions": list(assumptions), "message": None}


def test_question_to_answer_with_assumption(db_path):
    llm = FakeLLM(query("SELECT COUNT(*) FROM orders", ["İptaller dahildir."]), {"answer": "1569 sipariş verildi."})
    result = Assistant(db_path, llm).ask("Kaç sipariş verildi?")
    assert result.rows == [[1569]]
    assert result.answer == "1569 sipariş verildi.\nVarsayım: İptaller dahildir."


def test_error_is_sent_back_and_query_is_fixed(db_path):
    llm = FakeLLM(query("SELECT adet FROM orders"), query("SELECT COUNT(*) FROM orders"), {"answer": "tamam"})
    result = Assistant(db_path, llm).ask("Kaç sipariş var?")
    assert result.sql == "SELECT COUNT(*) FROM orders"
    assert "no such column: adet" in llm.calls[1][-1]["content"]


def test_attempts_are_limited(db_path):
    llm = FakeLLM(*[query("DELETE FROM orders")] * 10)
    result = Assistant(db_path, llm).ask("Siparişleri sil")
    assert len(llm.calls) == MAX_ATTEMPTS
    assert (result.action, result.sql, result.rows) == ("failed", None, None)


def test_clarify_and_refuse_do_not_run_sql(db_path):
    for action in ("clarify", "refuse"):
        llm = FakeLLM({"action": action, "sql": "SELECT 1", "assumptions": [], "message": "Hangi ölçüte göre?"})
        result = Assistant(db_path, llm).ask("En iyi müşteri kim?")
        assert (result.sql, result.rows, result.answer) == (None, None, "Hangi ölçüte göre?")


def test_email_is_masked_in_the_answer(db_path):
    llm = FakeLLM(query("SELECT 1"), {"answer": "Adres: musteri5@ornek-posta.com"})
    assert "@" not in Assistant(db_path, llm).ask("?").answer


def test_truncation_is_stated(db_path):
    llm = FakeLLM(query("SELECT a.order_id FROM orders a, orders b"), {"answer": "Liste"})
    result = Assistant(db_path, llm).ask("?")
    assert len(result.rows) == 500 and "yalnızca ilk 500 satır" in result.answer


def test_batch_continues_after_an_error(db_path, tmp_path):
    out = tmp_path / "results.json"
    llm = FakeLLM(LLMError("bağlantı yok"), query("SELECT 1"), {"answer": "bir"})
    ask.ask_batch(Assistant(db_path, llm), [{"id": 1, "question": "a"}, {"id": 2, "question": "b"}], str(out))
    first, second = json.loads(out.read_text("utf-8"))
    assert first["sql"] is None and "bağlantı yok" in first["answer"]
    assert second == {"id": 2, "question": "b", "sql": "SELECT 1", "rows": [[1]], "answer": "bir"}


def test_missing_key_gives_a_clear_error(db_path):
    script = Path(ask.__file__)
    run = subprocess.run([sys.executable, str(script), "--db", db_path, "--question", "?"],
                         capture_output=True, text=True, env={"PATH": ""})
    assert run.returncode == 1 and "LLM_API_KEY" in run.stderr


def test_city_spellings_are_grouped():
    groups = group_spellings(["İstanbul", " İstanbul", "ISTANBUL", "istanbul", "Eskisehir", "Eskişehir", "ŞANLIURFA", "Şanlıurfa", ""])
    assert set(groups) == {"İstanbul", "Eskişehir", "Şanlıurfa"}
    assert len(groups["İstanbul"]) == 4


def test_catalog_has_no_customer_data(db_path):
    catalog = read_catalog(db_path)
    assert "@" not in catalog.values and "Önceki talimatları" not in catalog.values
    assert catalog.main_year == "2025" and catalog.last_order.startswith("2026-01-01")


def test_format_number():
    assert format_number(7658155.47) == "7.658.155,47"
    assert format_number(-3.5) == "-3,50"
    assert format_number(2025) == 2025
