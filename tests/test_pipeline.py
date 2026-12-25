"""Akış: model yerine sırayla hazır yanıt veren sahte bir istemci kullanılır, API çağrılmaz."""

import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import ask
from make_db import build

from asistan import prompts
from asistan.catalog import group_spellings, read_catalog
from asistan.llm import LLMError
from asistan.pipeline import MAX_ATTEMPTS, Assistant, Result, format_number, remember


class FakeLLM:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []
        self.model, self.usage = "gpt-6.1-terra", {"input": 0, "cached": 0, "output": 0}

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


def test_email_in_the_question_never_reaches_the_model(db_path):
    question = "ali@ornek-posta.com adresli müşteri kim?"
    llm = FakeLLM(query("SELECT 1"), {"answer": "1"}, query("SELECT 1"), {"answer": "1"})
    assistant = Assistant(db_path, llm)
    history = remember([], question, assistant.ask(question))
    assistant.ask(question, history)
    assert len(llm.calls) == 4 and "ali@" not in json.dumps(llm.calls)


def test_truncation_is_stated(db_path):
    llm = FakeLLM(query("SELECT a.order_id FROM orders a, orders b"), {"answer": "Liste"})
    result = Assistant(db_path, llm).ask("?")
    assert len(result.rows) == 500 and "yalnızca ilk 500 satır" in result.answer


def test_wrong_number_in_the_answer_is_replaced(db_path):
    llm = FakeLLM(query('SELECT COUNT(*) AS "Sipariş sayısı" FROM orders'), {"answer": "999 sipariş verildi."})
    assert Assistant(db_path, llm).ask("Kaç sipariş var?").answer == "Sipariş sayısı: 1569"


@pytest.mark.parametrize("sql, text, accepted", [
    ("SELECT 0 AS adet", "Bu dönemde kayıt bulunamadı.", True),
    ("SELECT 0 AS adet", "Bu dönem için veri mevcut değil.", True),
    ("SELECT 0 AS adet", "Bu üründen hiç satılmamış.", True),
    ("SELECT 0 AS adet", "İptal edilen sipariş bulunmamaktadır.", True),
    ("SELECT 0 AS adet", "999 sipariş verildi.", False),
    ("SELECT 0 AS adet", "999 sipariş bulundu.", False),
    ("SELECT 0 AS adet", "999 sipariş bulunmaktadır.", False),
    ("SELECT -7.06 AS oran", "Ciro %7,06 azaldı.", True),
    ("SELECT -7.06 AS oran", "Ciro %7,06 arttı.", False),
    ("SELECT 1 AS adet", "  ", False),
])
def test_zero_negative_and_empty_answers(db_path, sql, text, accepted):
    answer = Assistant(db_path, FakeLLM(query(sql), {"answer": text})).ask("?").answer
    assert (answer == text) if accepted else answer.startswith(("adet: ", "oran: "))


def test_answer_step_sees_the_query_but_no_needless_date_range(db_path):
    llm = FakeLLM(query("SELECT 5", ["Mayıs 2025 alındı."]), {"answer": "5"}, query("SELECT 0"), {"answer": "0"})
    assistant = Assistant(db_path, llm)
    assistant.ask("?")
    assistant.ask("?")
    nonzero, zero = llm.calls[1][-1]["content"], llm.calls[3][-1]["content"]
    assert "SELECT 5" in nonzero and "Mayıs 2025 alındı." in nonzero and "siparis_araligi" not in nonzero
    assert "2025-01-01 - 2026-01-01" in zero


def test_result_is_kept_when_the_answer_call_fails(db_path):
    llm = FakeLLM(query('SELECT COUNT(*) AS "Sipariş sayısı" FROM orders', ["İptaller dahildir."]), LLMError("kesildi"))
    result = Assistant(db_path, llm).ask("Kaç sipariş var?")
    assert result.rows == [[1569]]
    assert result.answer == "Sipariş sayısı: 1569\nVarsayım: İptaller dahildir."


def test_database_values_never_enter_the_system_message(db_path):
    llm = FakeLLM({"action": "clarify", "sql": None, "assumptions": [], "message": "?"})
    Assistant(db_path, llm).ask("Merhaba")
    system, values, question = llm.calls[0]
    assert "Uyku Tulumu" in values["content"] and values["role"] == "user"
    assert "Uyku Tulumu" not in system["content"] and "Diyarbak" not in system["content"]
    assert question["content"] == "Soru: Merhaba"


def test_batch_continues_after_an_error(db_path, tmp_path):
    out = tmp_path / "results.json"
    llm = FakeLLM(LLMError("bağlantı yok"), query("SELECT 1"), {"answer": "Sonuç 1."})
    ask.ask_batch(Assistant(db_path, llm), [{"id": 1, "question": "a"}, {"id": 2, "question": "b"}], str(out))
    first, second = json.loads(out.read_text("utf-8"))
    assert first["sql"] is None and "bağlantı yok" in first["answer"]
    assert second == {"id": 2, "question": "b", "sql": "SELECT 1", "rows": [[1]], "answer": "Sonuç 1."}


def test_missing_key_gives_a_clear_error(db_path):
    script = Path(ask.__file__)
    run = subprocess.run([sys.executable, str(script), "--db", db_path, "--question", "?"],
                         capture_output=True, text=True, env={"PATH": ""})
    assert run.returncode == 1 and "LLM_API_KEY" in run.stderr


def test_output_cannot_overwrite_the_inputs(db_path, tmp_path):
    questions = tmp_path / "questions.json"
    questions.write_text('[{"id": 1, "question": "a"}]', "utf-8")
    link = tmp_path / "link.json"
    link.symlink_to(db_path)
    before = Path(db_path).read_bytes()
    for out in (db_path, str(link), str(questions)):
        run = subprocess.run([sys.executable, ask.__file__, "--db", db_path, "--batch", str(questions), "--out", out],
                             capture_output=True, text=True, env={"PATH": "", "LLM_API_KEY": "x"})
        assert run.returncode == 2 and "girdi dosyasını gösteriyor" in run.stderr
    assert Path(db_path).read_bytes() == before


def test_temporary_file_never_hits_another_file(db_path, tmp_path):
    neighbour = tmp_path / "out.tmp"
    neighbour.write_text("veri", "utf-8")
    ask.save([], str(tmp_path / "out"))
    assert neighbour.read_text("utf-8") == "veri" and (tmp_path / "out").read_text("utf-8") == "[]"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["out", "out.tmp"]


def test_previous_results_are_kept(tmp_path):
    out = tmp_path / "results.json"
    ask.prepare_output(str(out))
    assert [path.name for path in tmp_path.iterdir()] == ["results.json"]
    out.write_text("eski sonuç", "utf-8")
    ask.prepare_output(str(out))
    ask.prepare_output(str(out))  # ilk koşu başlamadan kesildi, ikincisi yedeği boş dosyayla ezmemeli
    assert (tmp_path / "results.json.onceki").read_text("utf-8") == "eski sonuç" and out.read_text("utf-8") == "[]"


def test_missing_output_folder_is_created(tmp_path):
    out = tmp_path / "yeni" / "klasör" / "results.json"
    ask.prepare_output(str(out))
    assert out.read_text("utf-8") == "[]"


def test_empty_or_broken_orders_do_not_crash(tmp_path):
    path = tmp_path / "bos.db"
    build(path)
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE orders SET order_ts = 'bozuk' WHERE order_id = 1")
        conn.execute("UPDATE products SET name = ? WHERE product_id = 1", ("uzun " * 60,))
    assert read_catalog(str(path)).main_year == "2025"
    assert "uzun uzun" not in read_catalog(str(path)).values
    with sqlite3.connect(path) as conn:
        conn.execute("DELETE FROM orders")
    llm = FakeLLM(query("SELECT COUNT(*) FROM orders"), {"answer": "0 sipariş var."})
    assert Assistant(str(path), llm).ask("Kaç sipariş var?").rows == [[0]]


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


def test_remember_keeps_the_whole_conversation_with_sql():
    history = remember([], "Mart cirosu?", Result("10 TL", "query", "SELECT 10", [[10]]))
    history = remember(history, "En iyi müşteri?", Result("Neye göre?", "clarify"))
    assert [message["role"] for message in history] == ["user", "assistant", "user", "assistant"]
    assert "SELECT 10" in history[1]["content"] and history[3]["content"] == "Neye göre?"


def test_history_is_sent_as_separate_messages(db_path):
    history = [{"role": "user", "content": "Kuponları kıyasla"}, {"role": "assistant", "content": "Neye göre?"}]
    llm = FakeLLM(query("SELECT COUNT(*) FROM orders"), {"answer": "1569"})
    Assistant(db_path, llm).ask("Sipariş sayısına göre", history)
    assert llm.calls[0][2:4] == history
    assert llm.calls[0][4]["role"] == "user" and llm.calls[0][4]["content"].endswith("Soru: Sipariş sayısına göre")
    assert json.loads(llm.calls[1][1]["content"])["onceki_konusma"] == history


def test_relative_dates_follow_the_real_calendar(db_path, monkeypatch):
    monkeypatch.setattr(prompts, "today", lambda: "2027-01-10")
    llm = FakeLLM(query("SELECT 1"), {"answer": "1"})
    Assistant(db_path, llm).ask("Bu yıl kaç sipariş geldi?")
    rules = [line for line in llm.calls[0][0]["content"].splitlines() if line.startswith("- ")]
    assert "2027-01-10" in next(line for line in rules if '"Bu yıl"' in line)
    assert "2026-01-01" in next(line for line in rules if "ilk günü verinin bittiği" in line)  # verinin son günü
    months = next(line for line in rules if "Yılı hiç belirtilmemiş" in line)
    assert "Ocak 2025, Şubat 2025" in months and "Aralık 2025." in months and "2026" not in months  # tek günlük Ocak 2026 alınmaz
    assert prompts.recent_months("2026-05-09").startswith("Haziran 2025, ") and prompts.recent_months("2026-05-09").endswith(", Mayıs 2026")
    assert prompts.recent_months("yok") == "yok"
    assert prompts.current_periods("2026-12-25", "2023-01-01", "2026-05-15") == (
        "Bu yıl 2026 (siparişi var), geçen yıl 2025 (siparişi var), bu ay 2026-12 (siparişi yok), geçen ay 2026-11 (siparişi yok).")
    assert "Bu yıl 2027 (siparişi yok)" in prompts.current_periods("2027-01-10", "yok", "yok")  # boş tablo
    assert "geçen ay 2026-12 (siparişi var)" in prompts.current_periods("2027-01-10", "2025-01-01", "2026-12-31")


def test_today_is_the_real_day_in_turkey():
    turkey = timezone(timedelta(hours=3))
    before, given, after = datetime.now(turkey), prompts.today(), datetime.now(turkey)
    assert given in {f"{before:%Y-%m-%d}", f"{after:%Y-%m-%d}"}


def test_missing_part_is_stated_before_the_answer(db_path):
    note = "Kargo süresi veride tutulmuyor."
    llm = FakeLLM(query("SELECT COUNT(*) FROM orders", ["İptaller dahildir."]) | {"message": note}, {"answer": "1569 sipariş var."})
    result = Assistant(db_path, llm).ask("Kaç sipariş var, kaç günde gitmiş?")
    assert result.answer == f"{note}\n1569 sipariş var.\nVarsayım: İptaller dahildir."
    assert note in llm.calls[1][-1]["content"]  # anlatım adımı notu görür, tekrarlamaz
