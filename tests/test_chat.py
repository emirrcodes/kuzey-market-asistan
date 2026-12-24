"""Sohbet ekranı ve kaydı. Klavye yerine hazır satırlar, model yerine sahte istemci kullanılır."""

import io
import json
import stat

import pytest
from rich.console import Console
from test_pipeline import FakeLLM, query

import ask
from asistan.chat import Chat, CommandCompleter, break_lines, clean
from asistan.chat_store import ChatStore, history_of
from asistan.llm import LLMError
from asistan.pipeline import Assistant, Result

MEASURED = {"seconds": 1.0, "input_tokens": 0, "cached_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
ONE = [query("SELECT 1 AS \"Sayı\""), {"answer": "Sonuç 1."}]


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("KUZEY_SOHBET_KLASORU", str(tmp_path / "sohbetler"))
    return tmp_path / "sohbetler"


def talk(db_path, llm, *lines, width=100):
    """Verilen satırları yazar, Ctrl+D ile çıkar. Ekrandaki metni ve sohbeti döndürür."""
    script = iter(lines)

    def read(_prompt):
        line = next(script, EOFError())
        if isinstance(line, BaseException):
            raise line
        return line

    console = Console(file=io.StringIO(), width=width, highlight=False)
    chat = Chat(Assistant(db_path, llm), db_path, console, read)
    assert chat.run() == 0
    return console.file.getvalue(), chat


def test_follow_up_question_carries_the_whole_history(db_path):
    llm = FakeLLM(*ONE * 2)
    screen, chat = talk(db_path, llm, "Mart cirosu?", "peki nisan?")
    sent = llm.calls[2]
    assert sent[2]["content"] == "Soru: Mart cirosu?" and "SELECT 1" in sent[3]["content"]
    assert len(chat.chat["turns"]) == 2 and screen.count("Sonuç 1.") == 2


def test_chat_survives_a_restart(db_path):
    talk(db_path, FakeLLM(*ONE), "Mart cirosu?")
    llm = FakeLLM(*ONE)
    screen, chat = talk(db_path, llm, "/gecmis", "/ac 1", "peki nisan?")
    assert "Mart cirosu?" in screen and "1 soru hatırlanıyor" in screen
    assert llm.calls[0][2]["content"] == "Soru: Mart cirosu?"
    assert len(ChatStore(db_path).all()) == 1 and len(chat.chat["turns"]) == 2


def test_chats_of_another_database_are_not_listed(db_path, tmp_path):
    talk(db_path, FakeLLM(*ONE), "Mart cirosu?")
    assert ChatStore(str(tmp_path / "baska.db")).all() == []


def test_files_are_private_and_hold_no_email(db_path, folder):
    talk(db_path, FakeLLM(*ONE), "ali@ornek-posta.com kim?")
    (path,) = folder.iterdir()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert "ali@" not in path.read_text("utf-8")


def test_delete_asks_first_and_really_deletes(db_path, folder):
    talk(db_path, FakeLLM(*ONE), "Mart cirosu?")
    screen, _ = talk(db_path, FakeLLM(), "/gecmis", "/sil 1", "h")
    assert "Silinmedi" in screen and len(list(folder.iterdir())) == 1
    talk(db_path, FakeLLM(), "/gecmis", "/sil 1", EOFError())
    assert len(list(folder.iterdir())) == 1
    talk(db_path, FakeLLM(), "/gecmis", "/sil 1", "evet")
    assert list(folder.iterdir()) == []


def test_deleting_the_open_chat_starts_an_empty_one(db_path, folder):
    llm = FakeLLM(*ONE * 2)
    talk(db_path, llm, "Mart cirosu?", "/gecmis", "/sil 1", "e", "Nisan cirosu?")
    assert len(llm.calls[2]) == 3  # sistem, veri, soru: silinen konuşma modele gitmez
    assert len(list(folder.iterdir())) == 1


def test_a_deleted_chat_cannot_be_opened_from_the_old_list(db_path, folder):
    talk(db_path, FakeLLM(*ONE), "Mart cirosu?")
    screen, chat = talk(db_path, FakeLLM(), "/gecmis", "/sil 1", "e", "/ac 1")
    assert "kayıtlı sohbet yok" in screen and chat.chat["turns"] == []


def test_numbers_follow_the_list_on_the_screen(db_path):
    """Listeden sonra soru sorulunca sıra değişir. Numara yine ekrandaki satırı göstermeli, yoksa yanlış sohbet silinir."""
    store = ChatStore(db_path)
    for name, updated in (("eski", "2026-01-01T10:00:00"), ("yeni", "2026-01-02T10:00:00")):
        chat = store.new()
        store.add(chat, name, Result("cevap", "refuse"), MEASURED)
        path = store.folder / f"{chat['id']}.json"
        path.write_text(json.dumps(chat | {"updated": updated}), "utf-8")
    talk(db_path, FakeLLM(*ONE), "/gecmis", "bugünkü soru", "/sil 1", "e")
    assert sorted(chat["title"] for chat in store.all()) == ["bugünkü soru", "eski"]


@pytest.mark.parametrize("number", ["0", "-1", "99", "abc", "", "²"])
def test_wrong_number_is_explained(db_path, number):
    talk(db_path, FakeLLM(*ONE), "Mart cirosu?")
    screen, _ = talk(db_path, FakeLLM(), "/gecmis", f"/ac {number}")
    assert "1 ile 1 arasında" in screen


def test_errors_and_cancel_do_not_end_the_chat(db_path):
    llm = FakeLLM(LLMError("bağlantı koptu"), KeyboardInterrupt(), *ONE)
    llm.complete = lambda messages, schema, original=llm.complete: _raise_interrupts(original(messages, schema))
    screen, chat = talk(db_path, llm, "bir", "iki", KeyboardInterrupt(), "üç")
    assert "bağlantı koptu" in screen and "iptal edildi" in screen and "/cikis" in screen
    assert [turn["question"] for turn in chat.chat["turns"]] == ["üç"]


def _raise_interrupts(reply):
    if isinstance(reply, KeyboardInterrupt):
        raise reply
    return reply


def test_unwritable_folder_does_not_lose_the_answer(db_path, tmp_path, monkeypatch):
    (tmp_path / "dosya").write_text("", "utf-8")
    monkeypatch.setenv("KUZEY_SOHBET_KLASORU", str(tmp_path / "dosya"))
    screen, chat = talk(db_path, FakeLLM(*ONE * 2), "Mart cirosu?", "peki nisan?")
    assert "diske yazılamadı" in screen and screen.count("Sonuç 1.") == 2 and len(chat.chat["turns"]) == 2


def test_broken_chat_file_is_skipped_not_deleted(db_path, folder):
    talk(db_path, FakeLLM(*ONE), "Mart cirosu?")
    for name, text in (("bozuk.json", "{yarım"), ("liste.json", "[]"), ("eksik.json", '{"id": "eksik"}')):
        (folder / name).write_text(text, "utf-8")
    assert len(ChatStore(db_path).all()) == 1 and len(list(folder.iterdir())) == 4


def test_commands(db_path):
    llm = FakeLLM(query("SELECT 'Ev | [red]Yaşam' AS \"Ad\", 1234.5 AS \"Ciro\" UNION ALL SELECT 'b', NULL"), {"answer": "Liste: 1.234,50"})
    screen, _ = talk(db_path, llm, "/sql", "/tablo", "Liste?", "/TABLO", "/sql", "/yardım", "/geçmiş", "/yok", "/çıkış", "ulaşılmaz")
    assert screen.count("henüz bir sorgu çalışmadı") == 2
    assert "Ev | [red]Yaşam" in screen and "1.234,50" in screen and "yok" in screen
    assert "SELECT" in screen and "/yok diye bir komut yok" in screen and "ulaşılmaz" not in screen


@pytest.mark.parametrize("width", [30, 44, 60, 100])
def test_numbers_are_never_cut_on_a_narrow_screen(db_path, width):
    names = ("Ana kategori", "Sipariş sayısı", "Ciro", "İade tutarı")
    row = ("Elektronik", 1748, 3038018.39, 154456.22)
    answer = "| " + " | ".join(names) + " |\n|---|---:|---:|---:|\n| Elektronik | 1748 | 3.038.018,39 TL | 154.456,22 TL |"
    llm = FakeLLM(query("SELECT 'Elektronik' AS \"Ana kategori\", 1748 AS \"Sipariş sayısı\", 3038018.39 AS \"Ciro\", "
                        "154456.22 AS \"İade tutarı\""), {"answer": answer})
    screen, chat = talk(db_path, llm, "tablo yap", "/tablo", width=width)
    assert tuple(chat.chat["turns"][0]["rows"][0]) == row
    assert screen.count("3.038.018,39") == 2 and screen.count("154.456,22") == 2


def test_database_text_cannot_control_the_terminal(db_path):
    llm = FakeLLM(query("SELECT char(27) || '[2J' || char(27) || ']0;ele gecirildi' || char(7) AS \"Ad\""),
                  {"answer": "Ad: \x1b[2J\x1b]0;ele\x07 \u202egeçirildi"})
    screen, _ = talk(db_path, llm, "Ad?", "/tablo")
    assert not {"\x1b", "\x07", "\u202e"} & set(screen)
    assert clean("a\x1b[31mb\u200b\nc\td") == "a[31mb\nc d"


def test_links_in_answers_show_their_address(db_path):
    llm = FakeLLM(query("SELECT 1"), {"answer": "1 [buraya tıkla](https://kotu.example)"})
    screen, _ = talk(db_path, llm, "?")
    assert "https://kotu.example" in screen


def test_history_file_and_memory_agree(db_path):
    llm = FakeLLM(*ONE * 3)
    _, chat = talk(db_path, llm, "bir", "iki", "üç")
    assert llm.calls[4][2:-1] == history_of(chat.chat)[:4]


def test_command_completion():
    class Document:
        def __init__(self, text):
            self.text_before_cursor = text
    names = lambda text: [item.text for item in CommandCompleter().get_completions(Document(text), None)]  # noqa: E731
    assert names("/s") == ["/sql", "/sil"] and names("/ç") == ["/cikis"] and names("mart") == [] and names("/ac 1") == []


def test_sql_is_split_into_lines_without_touching_quotes():
    assert break_lines("SELECT 'A FROM B' FROM t WHERE x") == "SELECT 'A FROM B'\nFROM t\nWHERE x"


# Tek soru modunda geri soru

def one_question(db_path, monkeypatch, llm, *answers, interactive=True):
    replies = iter(answers)
    monkeypatch.setattr(ask, "interactive", lambda: interactive)
    monkeypatch.setattr("builtins.input", lambda _prompt: next(replies))
    return ask.ask_one(Assistant(db_path, llm), "Hedefi tutturduk mu?")


CLARIFY = {"action": "clarify", "sql": None, "assumptions": [], "message": "Hedef kaç?"}


def test_clarifying_question_can_be_answered(db_path, monkeypatch, capsys):
    llm = FakeLLM(CLARIFY, *ONE)
    assert one_question(db_path, monkeypatch, llm, "1 milyon") == 0
    assert "Sonuç 1." in capsys.readouterr().out
    assert [message["content"] for message in llm.calls[1][2:4]] == ["Soru: Hedefi tutturduk mu?", "Hedef kaç?"]


def test_empty_reply_ends_it(db_path, monkeypatch):
    assert one_question(db_path, monkeypatch, FakeLLM(CLARIFY), "") == 0


def test_scripts_never_wait_for_a_reply(db_path, monkeypatch, capsys):
    assert one_question(db_path, monkeypatch, FakeLLM(CLARIFY), interactive=False) == 0  # input çağrılsaydı StopIteration verirdi
    assert capsys.readouterr().out == "Hedef kaç?\n"


def test_chat_refuses_to_start_without_a_terminal(db_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["ask.py", "--db", db_path, "--chat"])
    monkeypatch.setattr(ask, "interactive", lambda: False)
    with pytest.raises(SystemExit):
        ask.parse_args()
    assert "terminal ister" in capsys.readouterr().err
