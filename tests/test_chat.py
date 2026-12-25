"""Sohbet ekranı ve kaydı. Ekran gerçek tuş basışlarıyla sürülür, model yerine sahte istemci kullanılır."""

import asyncio
import json
import os
import stat
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta

import pytest
from test_pipeline import FakeLLM, query
from textual.events import Key, MouseScrollUp, Paste

import ask
from asistan import pipeline
from asistan.chat import COMMANDS, TURNS_SHOWN_ON_OPEN, ChatApp
from asistan.chat_store import Chat, ChatStore
from asistan.chat_widgets import Answer, ChatList, Composer, Dialog, Question, ResultTable, Welcome, break_lines, split_tables
from asistan.llm import LLMError
from asistan.output import clean
from asistan.pipeline import Assistant, Result

MEASURED = {"seconds": 1.0, "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
ONE = [query("SELECT 1 AS \"Sayı\""), {"answer": "Sonuç 1."}]


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("KUZEY_SOHBET_KLASORU", str(tmp_path / "sohbetler"))
    monkeypatch.setattr("asistan.chat.shutil.which", lambda _name: None)  # testler kullanıcının panosunu değiştirmesin
    return tmp_path / "sohbetler"


class SlowLLM(FakeLLM):
    """`release` verilene kadar cevap vermez."""

    def __init__(self, *replies):
        super().__init__(*replies)
        self.release = threading.Event()

    def complete(self, messages, schema):
        self.release.wait(10)
        return super().complete(messages, schema)


class Screen:
    """Testlerin ekranı kullanma biçimi: yaz, tuşa bas, görüneni oku."""

    def __init__(self, app, pilot):
        self.app, self.pilot = app, pilot

    async def press(self, *keys):
        await self.pilot.press(*keys)
        await self.pilot.pause()

    async def rush(self, *keys):
        """Tuşları, aralarında ekranın yetişmesini beklemeden gönderir."""
        for key in keys:
            self.app.post_message(Key(key, key if len(key) == 1 else None))
        await self.pilot.pause()
        await self.pilot.pause()

    async def send(self, text):
        """Yazıp Enter'a basar, cevap gelene kadar bekler."""
        await self.write(text)
        await self.press("enter")
        await self.until(lambda: self.app.thinking is None)

    async def write(self, text):
        self.app.query_one(Composer).focus()
        self.app.query_one(Composer).replace_text(text)
        await self.pilot.pause()
        self.app.query_one("#menu").display = False  # menü ayrı sınanır

    async def until(self, condition):
        for _ in range(500):
            if condition():
                break
            await self.pilot.pause(0.01)
        assert condition()
        await self.pilot.pause()

    @property
    def text(self):
        return "\n".join(strip.text for strip in self.app.screen._compositor.render_strips())

    @property
    def notices(self):
        return [notice.message for notice in self.app._notifications]


def talk(db_path, llm, steps, size=(120, 50), notifications=False):
    """Ekranı açar, adımları uygular. Uygulamayı döndürür."""
    app = ChatApp(Assistant(db_path, llm), db_path)

    async def run():
        async with app.run_test(size=size, notifications=notifications) as pilot:
            await pilot.pause()
            await steps(Screen(app, pilot))
    asyncio.run(run())
    return app


def say(db_path, *questions, reply=ONE):
    """Hazır cevaplı bir sohbet kaydeder."""
    async def steps(screen):
        for question in questions:
            await screen.send(question)
    return talk(db_path, FakeLLM(*reply * len(questions)), steps).chat


# Soru, cevap ve geçmiş

def test_follow_up_question_carries_the_whole_history(db_path):
    llm = FakeLLM(*ONE * 2)

    async def steps(screen):
        await screen.send("Mart cirosu?")
        await screen.send("peki nisan?")
        assert screen.text.count("Sonuç 1.") == 2 and screen.app.query_one(Composer).text == ""
    app = talk(db_path, llm, steps)
    assert llm.calls[2][2]["content"] == "Soru: Mart cirosu?" and "SELECT 1" in llm.calls[2][3]["content"]
    assert len(app.chat.turns) == 2


def test_history_file_and_memory_agree(db_path):
    chat = say(db_path, "bir", "iki", "üç")
    assert ChatStore(db_path).load(chat.id).history() == chat.history()


def test_chat_survives_a_restart(db_path):
    say(db_path, "Mart cirosu?")
    llm = FakeLLM(*ONE)

    async def steps(screen):
        await screen.send("/gecmis")
        await screen.press("home", "enter")
        assert "Sonuç 1." in screen.text
        await screen.send("peki nisan?")
    app = talk(db_path, llm, steps)
    assert llm.calls[0][2]["content"] == "Soru: Mart cirosu?"
    assert len(ChatStore(db_path).all()) == 1 and len(app.chat.turns) == 2


def test_long_chat_opens_with_its_last_turns_but_remembers_all(db_path):
    store, chat = ChatStore(db_path), Chat()
    for number in range(TURNS_SHOWN_ON_OPEN + 5):
        store.add(chat, f"soru {number}", Result("cevap", "refuse"), MEASURED)
    llm = FakeLLM(*ONE)

    async def steps(screen):
        await screen.app.open_chat(chat.id)
        assert len(screen.app.query(Question)) == TURNS_SHOWN_ON_OPEN
        await screen.until(lambda: f"soru {TURNS_SHOWN_ON_OPEN + 4}" in screen.text)
        await screen.send("yeni")
    talk(db_path, llm, steps)
    assert llm.calls[0][2]["content"] == "Soru: soru 0"


def test_suggestion_is_asked_with_one_key(db_path):
    async def steps(screen):
        assert screen.app.query(Welcome)
        screen.app.query_one("#suggestions").focus()
        await screen.press("enter")
        await screen.until(lambda: screen.app.chat.turns)
        assert not screen.app.query(Welcome) and "Sonuç 1." in screen.text
    talk(db_path, FakeLLM(*ONE), steps)


def test_a_new_chat_forgets_the_old_one(db_path):
    llm = FakeLLM(*ONE * 2)

    async def steps(screen):
        await screen.send("bir")
        await screen.press("ctrl+n")
        assert screen.app.query(Welcome)
        await screen.send("iki")
    talk(db_path, llm, steps)
    assert len(llm.calls[2]) == 3 and len(ChatStore(db_path).all()) == 2  # sistem, veri, soru


# Bekleme, iptal ve hata

@pytest.mark.parametrize("key", ["escape", "ctrl+c"])
def test_cancelled_question_leaves_no_trace(db_path, key):
    slow = SlowLLM(*ONE)

    async def steps(screen):
        await screen.write("yavaş soru")
        await screen.press("enter")
        await screen.until(lambda: "Sorgu yazılıyor" in screen.text)
        assert "İptal" in screen.text
        await screen.press(key)
        assert screen.app.thinking is None and "iptal edildi" in screen.text and "esc" not in screen.text
        slow.release.set()  # cevap iptalden sonra gelir
        await screen.until(lambda: len(slow.calls) == 1)
        await screen.pilot.pause(0.1)
        assert not screen.app.chat.turns and "Sonuç" not in screen.text
        slow.replies = list(ONE)
        await screen.send("yeni soru")
        assert "Sonuç 1." in screen.text
    app = talk(db_path, slow, steps)
    assert [turn["question"] for turn in app.chat.turns] == ["yeni soru"]


def test_cancel_stops_a_running_query(db_path):
    endless = "WITH RECURSIVE s(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM s) SELECT COUNT(*) FROM s"

    async def steps(screen):
        before = set(threading.enumerate())
        await screen.write("bitmeyen")
        await screen.press("enter")
        while "Sorgu çalışıyor" not in screen.text:  # pilot işlemcinin boşalmasını bekler, bu sorgu onu hiç boş bırakmaz
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)
        screen.app.post_message(Key("escape", None))
        await asyncio.sleep(2)
        assert not set(threading.enumerate()) - before  # sorgu arkada 10 saniyelik sınıra kadar sürmedi
        await screen.send("sonraki")
        assert "Sonuç 1." in screen.text
    talk(db_path, FakeLLM(query(endless), *ONE), steps)


def test_cancelled_question_does_not_touch_the_next_one(db_path):
    """İptal edilen sorunun cevabı, sonraki soru sürerken gelir."""
    late, late_done, second_started = threading.Event(), threading.Event(), threading.Event()

    class TwoQuestions(FakeLLM):
        def complete(self, messages, schema):
            if messages[-1]["content"] == "Soru: iptal":
                late.wait(10)
                self.usage["output"] += 5000
                late_done.set()
                return query("SELECT 'yanlış'")
            second_started.set()
            late_done.wait(10)
            self.usage["output"] += 1000
            return super().complete(messages, schema)

    async def steps(screen):
        await screen.write("iptal")
        await screen.press("enter")
        await screen.until(lambda: "Sorgu yazılıyor" in screen.text)
        await screen.press("escape")
        await screen.write("sonraki")
        await screen.press("enter")
        await screen.until(second_started.is_set)
        late.set()
        await screen.until(lambda: screen.app.thinking is None)
        assert "Sonuç 1." in screen.text
    (turn,) = talk(db_path, TwoQuestions(*ONE), steps).chat.turns
    assert turn["question"] == "sonraki" and turn["output_tokens"] == 2000


def test_query_that_misses_the_cancel_does_not_block_the_next_one(db_path, monkeypatch):
    """İptal, sorgu başlamak üzereyken gelirse durduracak bir şey bulamaz. Sorgu kendi bağlantısında kalmalı."""
    about_to_run, go, run_select = threading.Event(), threading.Event(), pipeline.run_select

    def delayed(conn, sql):
        if "s(n)" in sql:
            about_to_run.set()
            go.wait(10)
            return run_select(conn, sql, timeout=3)
        return run_select(conn, sql)
    monkeypatch.setattr(pipeline, "run_select", delayed)
    endless = "WITH RECURSIVE s(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM s) SELECT COUNT(*) FROM s"

    async def steps(screen):
        await screen.write("bir")
        await screen.press("enter")
        await screen.until(about_to_run.is_set)
        await screen.press("escape")
        go.set()
        await screen.send("iki")
        assert "Sonuç 1." in screen.text
    talk(db_path, FakeLLM(query(endless), *ONE), steps)


def test_cancel_wins_over_an_answer_that_arrives_right_after(db_path):
    slow = SlowLLM(*ONE)

    async def steps(screen):
        await screen.write("bir")
        await screen.press("enter")
        await screen.until(lambda: "Sorgu yazılıyor" in screen.text)
        screen.app.post_message(Key("escape", None))
        screen.app.post_message(screen.app.Finished(screen.app.thinking, "bir", Result("geç cevap", "refuse"), MEASURED))
        await screen.until(lambda: "iptal edildi" in screen.text)
        assert "geç cevap" not in screen.text and not screen.app.chat.turns
        slow.release.set()
    talk(db_path, slow, steps)


def test_nothing_else_starts_while_waiting(db_path, folder):
    slow = SlowLLM(*ONE)

    async def steps(screen):
        await screen.write("bir")
        await screen.press("enter")
        await screen.write("iki")
        await screen.press("enter")
        assert screen.app.query_one(Composer).text == "iki"  # yazılan kaybolmaz
        await screen.press("ctrl+n")
        assert len(screen.app.query(Question)) == 1 and any("Önce bu cevap" in notice for notice in screen.notices)
        slow.release.set()
        await screen.until(lambda: screen.app.thinking is None)
    assert [turn["question"] for turn in talk(db_path, slow, steps).chat.turns] == ["bir"]


def test_answer_may_arrive_while_a_dialog_is_open(db_path):
    slow = SlowLLM(*ONE)

    async def steps(screen):
        await screen.write("bir")
        await screen.press("enter")
        await screen.write("/yardim")
        await screen.press("enter")
        assert "Komutlar ve kısayollar" in screen.text
        slow.release.set()
        await screen.until(lambda: screen.app.thinking is None)
        await screen.pilot.resize_terminal(70, 40)
        await screen.press("escape")
        assert "Sonuç 1." in screen.text
    talk(db_path, slow, steps)


def test_quitting_does_not_wait_for_the_model(db_path):
    slow = SlowLLM(*ONE)

    async def steps(screen):
        before = set(threading.enumerate())
        await screen.write("bir")
        await screen.press("enter")
        assert all(thread.daemon for thread in set(threading.enumerate()) - before)  # yoksa program çıkarken modeli bekler
        await screen.press("ctrl+q")
    started = time.monotonic()
    talk(db_path, slow, steps)
    assert time.monotonic() - started < 5
    slow.release.set()


@pytest.mark.parametrize("step", ["open_guarded", "Meter"])
def test_error_before_the_question_is_sent_is_shown(db_path, monkeypatch, step):
    """Veritabanı o an kilitli olabilir. Ekran cevap beklemeye takılmaz."""
    def fail(*_):
        raise RuntimeError("kilitli")
    monkeypatch.setattr(f"asistan.chat.{step}", fail)

    async def steps(screen):
        await screen.send("bir")
        assert "kilitli" in screen.text
    talk(db_path, FakeLLM(), steps)


def test_errors_do_not_end_the_chat(db_path):
    async def steps(screen):
        await screen.send("bir")
        assert "sunucu: [2J kapalı" in screen.text and "\x1b" not in screen.text
        await screen.send("iki")
        assert "beklenmeyen" in screen.text  # programlama hatası da ekranı bekletmez
        await screen.send("üç")
        assert "Sonuç 1." in screen.text
    app = talk(db_path, FakeLLM(LLMError("sunucu: \x1b[2J kapalı"), RuntimeError("beklenmeyen"), *ONE), steps)
    assert [turn["question"] for turn in app.chat.turns] == ["üç"]


def test_unwritable_folder_does_not_lose_the_answer(db_path, tmp_path, monkeypatch):
    (tmp_path / "dosya").write_text("", "utf-8")
    monkeypatch.setenv("KUZEY_SOHBET_KLASORU", str(tmp_path / "dosya"))

    async def steps(screen):
        await screen.send("Mart cirosu?")
        await screen.send("peki nisan?")
        assert "diske yazılamadı" in screen.text and screen.text.count("Sonuç 1.") == 2
    assert len(talk(db_path, FakeLLM(*ONE * 2), steps).chat.turns) == 2


# Sohbet listesi

def test_list_is_grouped_by_day_and_marks_the_open_chat(db_path):
    store = ChatStore(db_path)
    now = datetime.now()
    for name, time_ in (("bugünkü", now), ("dünkü", now - timedelta(days=1)), ("eski", datetime(2026, 1, 2))):
        chat = Chat(id=name)
        store.add(chat, f"{name} soru", Result("cevap", "refuse"), MEASURED)
        (store.folder / f"{name}.jsonl").write_text(json.dumps(chat.turns[0] | {"time": time_.isoformat()}), "utf-8")

    async def steps(screen):
        lines = [line[:34].strip() for line in screen.text.split("\n")]
        assert [line for line in lines if line][1:7] == ["Bugün", "bugünkü soru", "Dün", "dünkü soru", "02.01.2026", "eski soru"]
        await screen.app.open_chat("eski")
        await screen.pilot.pause()
        assert "▌ eski soru" in screen.text
    talk(db_path, FakeLLM(), steps)


def test_delete_asks_first_and_really_deletes(db_path, folder):
    say(db_path, "Mart cirosu?")

    async def steps(screen):
        for keys, left in ((["d", "escape"], 1), (["d", "enter"], 1), (["d", "h"], 1), (["d", "e"], 0)):
            await screen.send("/gecmis")
            await screen.press("home", keys[0])
            assert "kalıcı olarak silinsin mi?" in screen.text
            await screen.press(keys[1])
            assert len(list(folder.iterdir())) == left
        assert "Mart cirosu?" not in screen.text
    talk(db_path, FakeLLM(), steps)


def test_deleting_the_open_chat_starts_an_empty_one(db_path, folder):
    llm = FakeLLM(*ONE * 2)

    async def steps(screen):
        await screen.send("Mart cirosu?")
        await screen.send("/sil")
        await screen.press("e")
        assert screen.app.query(Welcome)
        await screen.send("Nisan cirosu?")
    talk(db_path, llm, steps)
    assert len(llm.calls[2]) == 3 and len(list(folder.iterdir())) == 1  # silinen konuşma modele gitmez


def test_deleting_another_chat_keeps_the_open_one(db_path, folder):
    old = say(db_path, "eski")

    async def steps(screen):
        await screen.send("yeni")
        screen.app.delete_chat(screen.app.store.load(old.id))
        await screen.pilot.pause()
        await screen.press("e")
        assert "Sonuç 1." in screen.text
    assert talk(db_path, FakeLLM(*ONE), steps).chat.title == "yeni"
    assert [chat.title for chat in ChatStore(db_path).all()] == ["yeni"]


def test_delete_asks_with_the_title_on_disk(db_path, folder):
    """Sohbet başka pencerede silinip burada sürdürülürse diskteki kayıt yeni sorudan ibarettir."""
    async def steps(screen):
        await screen.send("eski başlık")
        next(folder.iterdir()).unlink()
        await screen.send("yeni başlık")
        await screen.send("/sil")
        assert "“yeni başlık”" in screen.text
    talk(db_path, FakeLLM(*ONE * 2), steps)


def test_chat_that_changed_after_the_question_is_not_deleted(db_path, folder):
    """Silme sorusu açıkken başka pencere aynı sohbete soru eklerse kullanıcı onu görmeden silmiş olur."""
    async def steps(screen):
        await screen.send("bir")
        await screen.send("/sil")
        store = ChatStore(db_path)
        store.add(store.load(screen.app.chat.id), "başka pencereden", Result("cevap", "refuse"), MEASURED)
        await screen.press("tab", "enter")
        assert "başka pencerede değişti" in screen.notices[-1]
    talk(db_path, FakeLLM(*ONE), steps)
    assert len(ChatStore(db_path).all()[0].turns) == 2


def test_fast_double_delete_opens_one_dialog(db_path):
    say(db_path, "bir")

    async def steps(screen):
        await screen.send("/gecmis")
        await screen.press("home")
        await screen.rush("d", "d")
        assert len(screen.app.screen_stack) == 2
    talk(db_path, FakeLLM(), steps)


def test_shortcuts_do_not_reach_behind_a_dialog(db_path):
    async def steps(screen):
        await screen.send("bir")
        await screen.send("/sil")
        await screen.press("ctrl+n", "ctrl+b", "ctrl+s", "ctrl+y")
        assert screen.app.chat.turns and screen.app.query_one("#sidebar").display and not screen.app.query(".sql-panel") and not screen.app.clipboard
        await screen.press("escape")
        assert not isinstance(screen.app.screen, Dialog)
    talk(db_path, FakeLLM(*ONE), steps)


def test_a_chat_deleted_elsewhere_is_explained(db_path, folder):
    say(db_path, "Mart cirosu?")

    async def steps(screen):
        await screen.send("/gecmis")
        next(folder.iterdir()).unlink()
        await screen.press("home", "enter")
        assert any("artık yok" in notice for notice in screen.notices)
        await screen.press("d")  # liste artık boş
    talk(db_path, FakeLLM(), steps)


def test_opening_a_chat_reads_its_latest_state(db_path):
    chat = say(db_path, "bir")

    async def steps(screen):
        ChatStore(db_path).add(ChatStore(db_path).load(chat.id), "başka pencereden", Result("cevap", "refuse"), MEASURED)
        await screen.app.open_chat(chat.id)
        await screen.pilot.pause()
        assert "başka pencereden" in screen.text
    talk(db_path, FakeLLM(), steps)


def test_chats_of_another_database_are_not_listed(db_path, tmp_path):
    say(db_path, "Mart cirosu?")
    assert ChatStore(str(tmp_path / "baska.db")).all() == []


def test_files_are_private_and_hold_no_email(db_path, folder):
    say(db_path, "ali@ornek-posta.com kim?")
    (path,) = folder.iterdir()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert "ali@" not in path.read_text("utf-8")


def test_broken_chat_file_is_skipped_not_deleted(db_path, folder):
    say(db_path, "Mart cirosu?")
    turn = json.loads(next(folder.iterdir()).read_text("utf-8"))
    broken = ["{yarım", "[]", "5", '{"time": "2026-01-01"}', json.dumps(turn | {"time": "dün"}), json.dumps(turn | {"time": 5}),
              *(json.dumps(turn | {name: value}) for name, value in (("question", None), ("answer", 5), ("rows", "x"), ("seconds", None)))]
    for number, text in enumerate(broken):
        (folder / f"bozuk{number}.jsonl").write_text(text, "utf-8")

    async def steps(screen):
        assert screen.text.count("Mart cirosu?") == 1
    talk(db_path, FakeLLM(), steps)
    assert len(list(folder.iterdir())) == 1 + len(broken)


# Görünüm

LIST = [query("SELECT 'Ev | [red]Yaşam' || char(10) AS \"[b]Ad\", 1234.5 AS \"Ciro\" UNION ALL SELECT 'b', NULL"), {"answer": "Liste: 1.234,50"}]


def test_sql_and_table_open_and_close(db_path):
    async def steps(screen):
        await screen.send("Liste?")
        assert "SELECT" not in screen.text  # teknik ayrıntı istenmeden görünmez
        for command in ("/TABLO", "/tablo"):
            await screen.send(command)
            shown = command == "/TABLO"
            assert ("Ev | [red]Yaşam" in screen.text) == ("[b]Ad" in screen.text) == ("1.234,50" in screen.text.replace("Liste: 1.234,50", "")) == shown
        await screen.press("ctrl+s")
        assert "SELECT 'Ev | [red]Yaşam' ||" in screen.text
        await screen.press("ctrl+s")
        assert "SELECT" not in screen.text
    talk(db_path, FakeLLM(*LIST), steps)


def test_time_and_cost_are_shown_under_every_answer(db_path):
    refusal = {"action": "refuse", "sql": None, "assumptions": [], "message": "Yalnızca okuyabilirim."}

    async def steps(screen):
        await screen.send("Sil!")  # sorgu yok, düğme de yok
        assert screen.text.count(" sn · 0,0000 $") == 1 and "▸" not in screen.text
        await screen.send("Liste?")
        await screen.press("ctrl+s")
        assert screen.text.count(" sn · 0,0000 $") == 2
        assert screen.text.index("▾ SQL") < screen.text.rindex(" sn · ") < screen.text.index("SELECT")
    talk(db_path, FakeLLM(refusal, *LIST), steps)


def test_opened_table_is_scrolled_into_view(db_path):
    llm = FakeLLM(*ONE * 3, query("SELECT 'ilk' UNION ALL SELECT 'orta' UNION ALL SELECT 'son satır'"), {"answer": "Üç satır."})

    async def steps(screen):
        for question in ("bir", "iki", "üç", "liste"):
            await screen.send(question)
        await screen.press("ctrl+t")
        await screen.until(lambda: "son satır" in screen.text)
    talk(db_path, llm, steps, size=(120, 30))


def test_buttons_work_with_the_mouse(db_path):
    async def steps(screen):
        await screen.send("Liste?")
        await screen.pilot.click("Button.sql")
        await screen.pilot.pause()
        assert "SELECT" in screen.text
    talk(db_path, FakeLLM(*LIST), steps)


@pytest.mark.parametrize("questions", [1, 6])
def test_nothing_jumps_when_a_panel_opens_or_closes(db_path, questions):
    """Her karede her satır ya eski ya yeni halindedir. Arada başka yere çizilirse ekran titremiş görünür."""
    say(db_path, *(f"soru {number}" for number in range(questions)), reply=LIST)

    async def steps(screen):
        await screen.app.open_chat(ChatStore(db_path).all()[0].id)
        await screen.pilot.pause()
        frames, draw = [], screen.app._display

        def display(*args):
            draw(*args)
            frames.append(screen.text.split("\n"))
        screen.app._display = display
        for keys in (["ctrl+s"], ["ctrl+s"], ["ctrl+t"], ["ctrl+s"], ["ctrl+s"], ["ctrl+t"], ["ctrl+s", "ctrl+t"], ["ctrl+s", "ctrl+t"]):
            for key in keys:
                before = screen.text.split("\n")
                frames.clear()
                await screen.press(key)
                after = screen.text.split("\n")
                assert before != after and frames
                assert all(line in (old, new) for frame in frames for line, old, new in zip(frame, before, after))
    talk(db_path, FakeLLM(), steps, size=(100, 30))


@pytest.mark.parametrize("target", ["Button.sql", "Button.table", ".table-panel"])
def test_typing_goes_to_the_text_box_after_a_click(db_path, target):
    async def steps(screen):
        await screen.send("Liste?")
        await screen.press("ctrl+t")
        await screen.pilot.click(target)
        await screen.press("a", "b")
        assert screen.app.query_one(Composer).text == "ab"
    talk(db_path, FakeLLM(*LIST), steps)


def test_typing_goes_to_the_text_box_after_a_clicked_suggestion(db_path):
    async def steps(screen):
        await screen.pilot.click("#suggestions", offset=(5, 1))
        await screen.until(lambda: screen.app.chat.turns)
        await screen.press("a", "b")
        assert screen.app.query_one(Composer).text == "ab"
    talk(db_path, FakeLLM(*ONE), steps)


def test_hovered_button_stands_out(db_path):
    """Duran, klavyeyle seçilen ve üstüne gelinen düğme birbirinden ayrılır."""
    async def steps(screen):
        await screen.send("Liste?")
        button = screen.app.query_one("Button.sql")
        resting = button.styles.background
        button.focus()
        await screen.pilot.pause()
        focused = button.styles.background
        await screen.pilot.hover("Button.sql")
        await screen.pilot.pause()
        assert len({resting, focused, button.styles.background}) == 3
    talk(db_path, FakeLLM(*LIST), steps)


def test_shortcut_without_a_result_is_explained(db_path):
    async def steps(screen):
        await screen.press("ctrl+s", "ctrl+y")
        assert ["henüz bir sorgu" in screen.notices[0], "Kopyalanacak" in screen.notices[1]] == [True, True]
        await screen.send("bir")
        await screen.press("ctrl+t")  # tek satırın tablosu yoktur
        assert "gösterilecek bir tablosu yok" in screen.notices[-1]
    talk(db_path, FakeLLM(*ONE), steps)


def test_copy(db_path):
    async def steps(screen):
        await screen.send("Liste?")
        copied = []
        for command in ("/kopyala", "/kopyala sql", "/kopyala TABLO"):
            await screen.send(command)
            copied.append(screen.app.clipboard)
        assert copied[0] == "Liste: 1.234,50" and copied[1].startswith("SELECT 'Ev")
        assert copied[2] == "[b]Ad\tCiro\nEv | [red]Yaşam\t1.234,50\nb\tyok"
    talk(db_path, FakeLLM(*LIST), steps)


@pytest.mark.parametrize("width", [30, 44, 60, 120])
def test_numbers_are_never_cut_on_a_narrow_screen(db_path, width):
    answer = "| Ana kategori | Sipariş sayısı | Ciro |\n|---|---:|---:|\n| Elektronik | 1748 | 3.038.018,39 TL |\n| Ev | 3 | 1,00 TL |"
    llm = FakeLLM(query("SELECT 'Elektronik', 1748, 3038018.39 UNION ALL SELECT 'Ev', 3, 1.0"), {"answer": answer})

    async def steps(screen):
        await screen.send("tablo yap")
        table = screen.app.query_one(ResultTable)
        table.focus()
        await screen.press(*["right"] * 40)  # sığmayan tablo sağa kayar
        assert "3.038.018,39 TL" in screen.text
    talk(db_path, llm, steps, size=(width, 40))


def test_database_text_cannot_control_the_terminal(db_path):
    llm = FakeLLM(query("SELECT char(27) || '[2J' || char(27) || ']0;ele gecirildi' || char(7) AS \"Ad\" UNION ALL SELECT 'x\ny'"),
                  {"answer": "Ad: \x1b[2J\x1b]0;ele\x07 \u202egeçirildi"})

    async def steps(screen):
        await screen.send("Ad? \x1b[31m [@click=app.exit()]tıkla[/]")
        await screen.press("ctrl+t")
        assert not {"\x1b", "\x07", "\u202e"} & set(screen.text)
        assert "]0;ele gecirildi" in screen.text and "x y" in screen.text and "[@click=app.exit()]tıkla[/]" in screen.text
    talk(db_path, llm, steps)
    assert clean("a\x1b[31mb\u200b\nc\td") == "a[31mb\nc d"


def test_text_box_is_cleaned_too(db_path):
    """Kayıtlı bir soru yukarı okla geri gelir, yapıştırılan metin de görünmez karakter taşıyabilir."""
    store, chat = ChatStore(db_path), Chat()
    store.add(chat, "eski\x1b[2J soru", Result("cevap", "refuse"), MEASURED)

    async def steps(screen):
        await screen.app.open_chat(chat.id)
        await screen.press("up")
        assert screen.app.query_one(Composer).text == "eski[2J soru"
        assert screen.app.query_one(Question).content.plain == "eski[2J soru"
        screen.app.post_message(Paste("\x1b]0;x\x07\u202eyapıştır"))
        await screen.pilot.pause()
        assert screen.app.query_one(Composer).text == "eski[2J soru]0;xyapıştır"
    talk(db_path, FakeLLM(), steps)


def test_answers_are_shown_as_plain_text(db_path):
    """Biçim yorumlansaydı `&#64;` gerçek @ işaretine, bağlantı da adresi görünmeyen bir yazıya dönerdi."""
    llm = FakeLLM(query("SELECT 64"), {"answer": "a&#64;b.com [red]x[/] [buraya tıkla](https://kotu.example)\n- **bir**"})

    async def steps(screen):
        await screen.send("?")
        assert "a&#64;b.com [red]x[/] [buraya tıkla](https://kotu.example)" in screen.text and "• bir" in screen.text
    talk(db_path, llm, steps)


def test_which_lines_become_a_table():
    assert list(split_tables("| ad |\n| --- |\n| - |\n| a |")) == [(["ad"], [["-"], ["a"]], "")]  # yalnızca ikinci satır ayraçtır
    assert list(split_tables("| ad |\n| a |\n| b |")) == [(["ad"], [["a"], ["b"]], "")]
    assert list(split_tables("önce\n| abc | 1 |")) == [(None, None, "önce"), (None, None, "| abc | 1 |")]


def test_long_answer_starts_at_its_question(db_path):
    llm = FakeLLM(query("SELECT 1"), {"answer": "\n".join(f"satır {i} 1" for i in range(60))})

    async def steps(screen):
        await screen.send("Uzun soru?")
        await screen.until(lambda: "Uzun soru?" in screen.text and "satır 0 1" in screen.text)
        assert "satır 59 1" not in screen.text
        for _ in range(4):
            await screen.press("pagedown")
        await screen.until(lambda: "satır 59 1" in screen.text)
    talk(db_path, llm, steps, size=(120, 30))


def test_answer_does_not_pull_back_a_reader(db_path):
    """Cevap beklenirken yukarı kaydırıp eskiyi okuyan kullanıcının yeri değişmez."""
    chat, slow = say(db_path, *(f"soru {number}" for number in range(6))), SlowLLM(*ONE)

    async def steps(screen):
        await screen.app.open_chat(chat.id)
        await screen.write("yeni")
        await screen.press("enter")
        await screen.pilot._post_mouse_events([MouseScrollUp], "#conversation", offset=(5, 5))
        await screen.press("pageup")
        read = screen.app.query_one("#conversation").scroll_target_y
        slow.release.set()
        await screen.until(lambda: screen.app.thinking is None)
        assert screen.app.query_one("#conversation").scroll_y == read
    talk(db_path, slow, steps, size=(120, 30))


def test_long_sql_is_opened_at_its_start(db_path):
    llm = FakeLLM(query("SELECT 1 AS ilk" + "".join(f" UNION ALL SELECT {n}" for n in range(2, 40))), {"answer": "Liste."})

    async def steps(screen):
        await screen.send("Liste?")
        await screen.press("ctrl+s")
        assert "▾ SQL" in screen.text and "AS ilk" in screen.text and "SELECT 39" not in screen.text
    talk(db_path, llm, steps, size=(80, 24))


def test_panel_that_fits_does_not_scroll(db_path):
    chat = say(db_path, *(f"soru {number}" for number in range(8)), reply=LIST)

    async def steps(screen):
        await screen.app.open_chat(chat.id)
        await screen.pilot.pause()
        conversation = screen.app.query_one("#conversation")
        before = conversation.scroll_y
        older = next(answer for answer in screen.app.query(Answer) if answer.region.y > conversation.region.y)
        await older.toggle("sql")
        await screen.pilot.pause()
        assert "SELECT" in screen.text and conversation.scroll_y == before > 0
    talk(db_path, FakeLLM(), steps, size=(120, 40))


def test_open_table_stays_visible_when_the_terminal_shrinks(db_path):
    llm = FakeLLM(query("SELECT 'ilk satır' AS \"Ad\" UNION ALL SELECT 'son satır'"), {"answer": "Bu uzun cevap dar ekranda satırlara bölünür. " * 30})

    async def steps(screen):
        await screen.send("Uzun?")
        await screen.press("ctrl+t")
        assert "ilk satır" in screen.text
        await screen.pilot.resize_terminal(50, 20)
        await screen.pilot.pause()
        assert "ilk satır" in screen.text and "son satır" in screen.text
    talk(db_path, llm, steps, size=(120, 35))


@pytest.mark.parametrize("size", [(80, 24), (60, 14), (120, 50)])
def test_last_row_of_a_long_table_can_be_reached(db_path, size):
    llm = FakeLLM(query("WITH RECURSIVE s(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM s WHERE n < 300) SELECT 'satır ' || n AS \"Ad\" FROM s"), {"answer": "Liste."})

    async def steps(screen):
        await screen.send("Liste?")
        await screen.press("ctrl+t")
        screen.app.query_one(".table-panel").focus()
        await screen.press("ctrl+end")
        await screen.until(lambda: "satır 300" in screen.text)
    talk(db_path, llm, steps, size=size)


def test_list_hides_on_a_narrow_terminal(db_path):
    say(db_path, "Mart cirosu?")

    async def steps(screen):
        assert "Bugün" not in screen.text
        await screen.press("ctrl+b")
        assert "Bugün" in screen.text
        screen.app.query_one(ChatList).focus()
        await screen.press("home", "enter")
        assert "Bugün" not in screen.text and "Sonuç 1." in screen.text  # seçince konuşmaya döner
        await screen.press("ctrl+b", "a", "enter")
        assert len(screen.app.query(Question)) == 1  # listenin örttüğü yazı kutusuna yazılmaz
        await screen.send("/gecmis")
        await screen.press("escape")
        assert "Bugün" not in screen.text
        await screen.pilot.resize_terminal(140, 40)
        await screen.pilot.pause()
        assert "Bugün" in screen.text
    talk(db_path, FakeLLM(), steps, size=(80, 30))


def test_new_chat_closes_the_list_on_a_narrow_terminal(db_path):
    async def steps(screen):
        await screen.press("ctrl+b", "ctrl+n")
        assert not screen.app.query_one("#sidebar").display and screen.app.query_one(Composer).has_focus
    talk(db_path, FakeLLM(), steps, size=(60, 30))


@pytest.mark.parametrize("height", [7, 8, 20])
def test_page_keys_move_in_the_right_direction(db_path, height):
    chat = say(db_path, *(f"soru {number}" for number in range(6)))

    async def steps(screen):
        await screen.app.open_chat(chat.id)
        await screen.pilot.pause()
        conversation = screen.app.query_one("#conversation")
        end = conversation.scroll_target_y
        await screen.press("pageup", "pageup")
        up = conversation.scroll_target_y
        await screen.press("pagedown")
        assert up < conversation.scroll_target_y < end
    talk(db_path, FakeLLM(), steps, size=(40, height))


@pytest.mark.parametrize("size", [(30, 25), (30, 12), (30, 8), (200, 60)])
def test_small_terminal_stays_usable(db_path, size):
    async def steps(screen):
        assert "En çok satan 5" in screen.text or size[1] < 12
        await screen.press("slash")
        assert "│ /" in screen.text and "/yeni" in screen.text  # menü yazı kutusunu ekrandan itmez
        await screen.press("escape", "backspace")
        await screen.send("kısa")
        await screen.send("/sil")
        assert "“kısa”" in screen.text.replace("\n", "")  # neyin silineceği görünür
        await screen.press("escape")
    talk(db_path, FakeLLM(*ONE), steps, size=size)


# Yazı kutusu ve komutlar

@pytest.mark.parametrize("before, keys", [("", "/sql"), ("/s", "ql"), ("", "/kopyala sql")])
def test_fast_typing_runs_the_typed_command(db_path, before, keys):
    async def steps(screen):
        await screen.send("Liste?")
        screen.app.query_one(Composer).replace_text(before)
        await screen.pilot.pause()
        await screen.rush(*keys, "enter")
        assert screen.app.clipboard.startswith("SELECT") if "kopyala" in keys else screen.app.query(".sql-panel")
        assert not isinstance(screen.app.screen, Dialog)
    talk(db_path, FakeLLM(*LIST), steps)


def test_fast_double_enter_opens_one_dialog(db_path):
    async def steps(screen):
        await screen.send("bir")
        await screen.rush(*"/sil", "enter", "enter")
        await screen.pilot.pause()
        assert len(screen.app.screen_stack) <= 2
    talk(db_path, FakeLLM(*ONE), steps)


def test_text_typed_right_after_enter_is_kept(db_path):
    async def steps(screen):
        await screen.rush(*"bir", "enter", *"iki")
        await screen.until(lambda: screen.app.chat.turns)
        assert screen.app.query_one(Composer).text == "iki"
    assert talk(db_path, FakeLLM(*ONE), steps).chat.title == "bir"


def test_command_menu(db_path):
    async def steps(screen):
        await screen.press("slash")
        assert all(name in screen.text for name in COMMANDS)
        await screen.press("s")
        assert "/sql" in screen.text and "/sil" in screen.text and "/yeni" not in screen.text
        await screen.press("down", "tab")
        assert screen.app.query_one(Composer).text == "/sql"
        await screen.press("escape")
        assert not screen.app.query_one("#menu").display
        screen.app.query_one(Composer).text = ""
        await screen.press("slash", "ç", "enter")  # /çıkış ve /cikis aynıdır
    assert talk(db_path, FakeLLM(), steps)._exit


def test_unknown_command_is_not_sent_to_the_model(db_path):
    async def steps(screen):
        await screen.send("/[red]yok[/]")
        await screen.until(lambda: "/[red]yok[/]" in screen.text)
    talk(db_path, FakeLLM(), steps, notifications=True)


def test_up_key_brings_back_earlier_questions(db_path):
    async def steps(screen):
        composer = screen.app.query_one(Composer)
        await screen.send("bir")
        await screen.send("iki")
        seen = []
        composer.replace_text("taslak")
        for key in ("up", "up", "up", "down", "down", "down"):
            await screen.press(key)
            seen.append(composer.text)
        assert seen == ["iki", "bir", "bir", "iki", "taslak", "taslak"]
    talk(db_path, FakeLLM(*ONE * 2), steps)


def test_pasted_lines_are_one_question(db_path):
    async def steps(screen):
        screen.app.post_message(Paste("birinci satır\nikinci satır"))
        await screen.pilot.pause()
        await screen.press("ctrl+j", "x", "enter")
        await screen.until(lambda: screen.app.chat.turns)
    assert talk(db_path, FakeLLM(*ONE), steps).chat.turns[0]["question"] == "birinci satır\nikinci satır\nx"


@pytest.mark.parametrize("keys, closed", [(["ctrl+d"], True), (["x", "ctrl+d"], False), (["ctrl+c"], False), (["ctrl+c", "ctrl+c"], True),
                                          (["ctrl+q"], True), (["escape"], False)])
def test_ways_to_quit(db_path, keys, closed):
    async def steps(screen):
        await screen.press(*keys)
        assert screen.app._exit == closed
    talk(db_path, FakeLLM(), steps)


# Kayıt dosyası

def test_full_disk_is_reported(db_path, folder):
    """Dosya boyutu sınırı dolu diski taklit eder. Yarım yazılan soru sessizce kaybolmamalı."""
    script = ("import resource, signal; from asistan.chat_store import *; from asistan.pipeline import Result\n"
              "signal.signal(signal.SIGXFSZ, signal.SIG_IGN); resource.setrlimit(resource.RLIMIT_FSIZE, (64, 64))\n"
              f"ChatStore({db_path!r}).add(Chat(), 'soru', Result('cevap', 'refuse'), {MEASURED!r})")
    run = subprocess.run([sys.executable, "-c", script], cwd=os.path.dirname(ask.__file__), capture_output=True, text=True)
    assert "OSError" in run.stderr


def test_two_windows_do_not_lose_each_others_turns(db_path):
    store = ChatStore(db_path)
    first = Chat()
    store.add(first, "bir", Result("cevap", "refuse"), MEASURED)
    second = store.load(first.id)
    store.add(first, "iki", Result("satır\u2028sonu", "refuse"), MEASURED)
    store.add(second, "üç", Result("cevap", "refuse"), MEASURED)
    assert [turn["question"] for turn in store.load(first.id).turns] == ["bir", "iki", "üç"]


def test_a_half_written_line_costs_only_itself(db_path, folder):
    store, chat = ChatStore(db_path), Chat()
    store.add(chat, "bir", Result("cevap", "refuse"), MEASURED)
    with open(folder / f"{chat.id}.jsonl", "a", encoding="utf-8") as file:
        file.write('\n{"question": "yar')
    store.add(chat, "iki", Result("cevap", "refuse"), MEASURED)
    assert [turn["question"] for turn in store.load(chat.id).turns] == ["bir", "iki"]


def test_sql_is_split_into_lines_without_touching_quotes():
    assert break_lines("SELECT 'A FROM B' FROM t WHERE x") == "SELECT 'A FROM B'\nFROM t\nWHERE x"


# Tek soru modu

def one_question(db_path, monkeypatch, llm, *answers, interactive=True):
    replies = iter(answers)
    monkeypatch.setattr(ask, "interactive", lambda: interactive)
    monkeypatch.setattr("builtins.input", lambda _prompt: next(replies))
    return ask.ask_one(Assistant(db_path, llm), "Hedefi tutturduk mu?")


CLARIFY = {"action": "clarify", "sql": None, "assumptions": [], "message": "Hedef \x1b[2Jkaç?"}


def test_clarifying_question_can_be_answered(db_path, monkeypatch, capsys):
    llm = FakeLLM(CLARIFY, *ONE)
    assert one_question(db_path, monkeypatch, llm, "1 milyon") == 0
    assert "Sonuç 1." in capsys.readouterr().out
    assert llm.calls[1][2]["content"] == "Soru: Hedefi tutturduk mu?" and llm.calls[1][-1]["content"] == "Soru: 1 milyon"


def test_empty_reply_ends_it(db_path, monkeypatch):
    assert one_question(db_path, monkeypatch, FakeLLM(CLARIFY), "") == 0


def test_scripts_never_wait_for_a_reply(db_path, monkeypatch, capsys):
    assert one_question(db_path, monkeypatch, FakeLLM(CLARIFY), interactive=False) == 0  # input çağrılsaydı StopIteration verirdi
    assert capsys.readouterr().out == "Hedef [2Jkaç?\n"


def test_terminal_without_turkish_letters_does_not_stop_it():
    run = subprocess.run([sys.executable, ask.__file__, "--help"], env={**os.environ, "PYTHONIOENCODING": "ascii"}, capture_output=True)
    assert run.returncode == 0 and b"T?rk?e" in run.stdout


def test_chat_refuses_to_start_without_a_terminal(db_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["ask.py", "--db", db_path, "--chat"])
    monkeypatch.setattr("sys.stdin", None)  # zamanlanmış görevlerde stdin hiç olmayabilir
    with pytest.raises(SystemExit):
        ask.parse_args()
    assert "terminal ister" in capsys.readouterr().err


def test_chat_option_opens_the_screen(db_path, monkeypatch):
    opened = []
    monkeypatch.setattr("sys.argv", ["ask.py", "--db", db_path, "--chat"])
    monkeypatch.setattr(ask, "interactive", lambda: True)
    monkeypatch.setattr(ask, "LLM", FakeLLM)
    monkeypatch.setattr(ChatApp, "run", lambda app: opened.append(app.db_path))
    assert ask.main() == 0 and opened == [db_path]
