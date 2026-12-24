"""Sohbet ekranı: python ask.py --db ecommerce_dev.db --chat

Tam ekran çalışır, kapanınca terminal eski haline döner. Ekranın parçaları chat_widgets.py, renkler ve yerleşim
chat.tcss, soru cevaplama pipeline.py, kayıt chat_store.py içindedir.
"""

import copy
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.content import Content
from textual.events import Resize
from textual.message import Message
from textual.theme import Theme
from textual.widgets import Footer, OptionList, Static

from .catalog import fold
from .chat_store import Chat, ChatStore
from .chat_widgets import (SUGGESTIONS, Answer, ChatList, Composer, Conversation, Dialog, Question, Thinking, Welcome, as_text,
                           break_lines, one_line)
from .cost import Meter
from .database import open_guarded
from .output import clean
from .pipeline import Assistant

COMMANDS = {
    "/yeni": "yeni bir sohbet başlatır",
    "/gecmis": "kayıtlı sohbetlere geçer",
    "/sil": "açık olan sohbeti siler",
    "/sql": "son SQL sorgusunu açar ya da kapatır",
    "/tablo": "son sorgunun bütün satırlarını açar ya da kapatır",
    "/kopyala": "son cevabı kopyalar. /kopyala sql, /kopyala tablo da olur",
    "/yardim": "komutları ve kısayolları gösterir",
    "/cikis": "çıkar",
}
SHORTCUTS = {
    "Enter": "soruyu gönderir",
    "Ctrl+J": "yeni satıra geçer",
    "Ctrl+S": "SQL'i açar ya da kapatır",
    "Ctrl+T": "tabloyu açar ya da kapatır",
    "Ctrl+Y": "son cevabı kopyalar",
    "↑ ↓": "bu sohbetteki önceki soruları getirir",
    "Esc": "süren soruyu iptal eder",
    "PgUp PgDn": "konuşmayı kaydırır",
    "Tab": "düğmeler ve sohbetler arasında gezer",
    "Ctrl+C": "seçili metni kopyalar, iki kez basılırsa çıkar",
}
TURNS_SHOWN_ON_OPEN = 30
WIDE_ENOUGH_FOR_LIST = 100  # sütun
TALL_ENOUGH_FOR_HEADER = 18  # satır
CHAT_ACTIONS = {"new_chat", "toggle_list", "toggle_part", "copy_last", "scroll_page", "cancel", "back"}  # pencere açıkken çalışmaz
THEME = Theme(
    # Yüzey renkleri bilerek griye yakındır: 256 renkli terminalde (macOS Terminal) en yakın renk maviye kaçmaz.
    name="kuzey", primary="#5eead4", secondary="#7dd3fc", accent="#c4b5fd", success="#86efac", warning="#fbbf24", error="#f87171",
    foreground="#e4e6ea", background="#111214", surface="#17191c", panel="#212428",
    variables={"border": "#5eead4", "border-blurred": "#3a3e44", "footer-key-foreground": "#5eead4", "footer-background": "#111214",
               "muted": "#9298a0"},
)


class Cancelled(Exception):
    """Kullanıcı soruyu iptal etti."""


class ChatApp(App):
    CSS_PATH = "chat.tcss"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        Binding("ctrl+n", "new_chat", "Yeni", priority=True),
        Binding("ctrl+b", "toggle_list", "Sohbetler", priority=True),
        Binding("escape", "cancel", "İptal", priority=True),  # yalnızca cevap beklenirken, check_action
        Binding("ctrl+q", "quit", "Çık", priority=True),
        Binding("escape", "back", show=False),
        Binding("ctrl+s", "toggle_part('sql')", show=False, priority=True),
        Binding("ctrl+t", "toggle_part('table')", show=False, priority=True),
        Binding("ctrl+y", "copy_last", show=False, priority=True),
        Binding("ctrl+c", "interrupt", show=False),
        Binding("pageup", "scroll_page(-1)", show=False, priority=True),
        Binding("pagedown", "scroll_page(1)", show=False, priority=True),
    ]

    class Step(Message):
        def __init__(self, thinking: Thinking, step: str):
            super().__init__()
            self.thinking, self.step = thinking, step

    class Finished(Message):
        def __init__(self, thinking: Thinking, question: str, outcome, measurement: dict):
            super().__init__()
            self.thinking, self.question, self.outcome, self.measurement = thinking, question, outcome, measurement

    def __init__(self, assistant: Assistant, db_path: str):
        super().__init__()
        self.register_theme(THEME)
        self.theme = THEME.name
        self.assistant, self.db_path = assistant, db_path
        self.store = ChatStore(db_path)
        self.chat = Chat()
        self.thinking: Thinking | None = None  # cevabı beklenen soru
        self.running = assistant  # o soruyu cevaplayan kopya
        self.interrupted_at = 0.0
        self.narrow: bool | None = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="header"):
            yield Static("◆ Kuzey Market", id="name")
            yield Static(Content(one_line(Path(self.db_path).name)), id="data")
        with Horizontal(id="main"):
            with Vertical(id="sidebar"):
                yield ChatList(id="chats")
            with Vertical(id="page"):
                yield Conversation()
                yield OptionList(id="menu")
                yield Composer(COMMANDS)
        yield Footer(compact=True)

    async def on_mount(self) -> None:
        self.query_one("#menu").can_focus = False
        self.query_one("#menu").display = False
        await self.show_chat(self.chat)

    # Soru sorma. Cevap ayrı bir iş parçacığında beklenir, ekran donmaz.

    async def ask(self, question: str) -> None:
        self.thinking = Thinking()
        self.refresh_bindings()
        with self.batch_update():
            await self.query(Welcome).remove()
            await self.query_one(Conversation).mount(Question(question), self.thinking)
            self.scroll_to_question()
            self.query_one(Composer).focus()  # öneriye tıklanmışsa odak onunla birlikte kaybolur
        self.running = assistant = copy.copy(self.assistant)  # ayrı sayaç: iptal edilen sorunun geç gelen tokenları sonrakine yazılmaz
        assistant.llm = copy.copy(assistant.llm)
        assistant.llm.usage = dict(assistant.llm.usage)
        # daemon: cevap beklenirken çıkılırsa program ağ isteğinin bitmesini beklemez
        threading.Thread(target=self.wait_for_answer, args=(assistant, self.thinking, question, self.chat.history()), daemon=True).start()

    def wait_for_answer(self, assistant: Assistant, thinking: Thinking, question: str, history: list[dict]) -> None:
        def on_step(step: str) -> None:
            if thinking is not self.thinking:
                raise Cancelled
            self.post_message(self.Step(thinking, step))

        try:
            assistant.conn = open_guarded(self.db_path)  # her soruya ayrı bağlantı: iptal edilip geç duran sorgu sonrakini bekletmez
            meter = Meter(assistant.llm)
            finished = self.Finished(thinking, question, assistant.ask(question, history, on_step), meter.read())
        except (Exception, KeyboardInterrupt) as error:  # iş parçacığı sessizce ölürse ekran sonsuza kadar bekler
            finished = self.Finished(thinking, question, error, {})
        self.post_message(finished)

    def on_chat_app_step(self, event: Step) -> None:
        event.thinking.step = event.step

    async def on_chat_app_finished(self, event: Finished) -> None:
        if event.thinking is not self.thinking:
            return  # bu soru iptal edildi
        with self.batch_update():
            await self.stop_waiting()
            if isinstance(event.outcome, BaseException):
                await self.say(str(event.outcome) or type(event.outcome).__name__, "error")
                return
            try:
                self.store.add(self.chat, event.question, event.outcome, event.measurement)
            except OSError as error:
                await self.say(f"Sohbet diske yazılamadı, yalnızca bu pencerede sürüyor: {error}", "error")
            conversation = self.query_one(Conversation)
            await conversation.mount(Answer(self.chat.turns[-1]))
            if not conversation.moved_by_user:  # beklerken yukarı çıkıp okuyorsa yeri değişmesin
                self.scroll_to_question()
            self.refresh_chats()

    async def stop_waiting(self) -> None:
        thinking, self.thinking = self.thinking, None
        self.refresh_bindings()
        await thinking.remove()

    # Olaylar

    async def on_composer_submitted(self, event: Composer.Submitted) -> None:
        composer = self.query_one(Composer)
        if event.text.startswith("/"):
            await self.command(event.text)
        elif not self.busy():
            composer.set_past([*composer.past, event.text])
            await self.ask(event.text)
        elif not composer.text:  # erken gönderilen soru kutuya geri konur
            composer.replace_text(event.text)

    async def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id == "menu":
            self.query_one(Composer).pick(event.option.id, run=True)
        elif event.option_list.id == "suggestions":
            self.query_one(Composer).pick(SUGGESTIONS[event.option_index], run=True)
        elif not self.busy():
            await self.open_chat(event.option.id)

    async def command(self, text: str) -> None:
        name, _, argument = text.partition(" ")
        match fold(name):  # /geçmiş, /GECMIS ve /gecmis aynıdır
            case "/yeni":
                await self.action_new_chat()
            case "/gecmis":
                self.show_list(True)
                self.query_one(ChatList).focus()
            case "/sil":
                self.delete_chat(self.store.load(self.chat.id) or self.chat)  # başlık diskteki halinden, başka pencere değiştirmiş olabilir
            case "/sql":
                await self.action_toggle_part("sql")
            case "/tablo":
                await self.action_toggle_part("table")
            case "/kopyala":
                self.copy(self.last_turn(), fold(argument))
            case "/yardim":
                self.show_help()
            case "/cikis":
                self.exit()
            case _:
                self.tell(f"{name} diye bir komut yok. / yazınca komutlar listelenir.", "warning")

    # Sohbetler

    async def show_chat(self, chat: Chat) -> None:
        self.chat = chat
        conversation = self.query_one(Conversation)
        with self.batch_update():
            await conversation.remove_children()
            if not chat.turns:
                await conversation.mount(Welcome())
            if hidden := len(chat.turns[:-TURNS_SHOWN_ON_OPEN]):
                await self.say(f"Baştaki {hidden} soru ekranda yok ama hatırlanıyor.", "note")
            shown = chat.turns[-TURNS_SHOWN_ON_OPEN:]
            await conversation.mount(*(part for turn in shown for part in (Question(turn["question"]), Answer(turn))))
            self.scroll_to_end()
            if self.narrow:
                self.show_list(False)
            self.query_one(Composer).set_past([turn["question"] for turn in chat.turns])
            self.query_one(Composer).focus()
            self.refresh_chats()

    async def open_chat(self, chat_id: str) -> None:
        if chat := self.store.load(chat_id):
            await self.show_chat(chat)
        else:
            self.tell("Bu sohbet artık yok, silinmiş olabilir.", "warning")
            self.refresh_chats()

    def delete_chat(self, chat: Chat | None) -> None:
        if self.busy() or isinstance(self.screen, Dialog):
            return
        if not chat or not chat.turns:
            self.tell("Bu sohbet henüz boş, silinecek bir şey yok.")
            return

        async def answered(confirmed: bool | None) -> None:
            if not confirmed:
                return
            now = self.store.load(chat.id)
            if now and now != chat:
                self.tell("Bu sohbet başka pencerede değişti, silinmedi.", "warning")
                return
            try:
                self.store.delete(chat.id)
            except OSError as error:
                self.tell(f"Silinemedi: {error}", "error")
                return
            if chat.id == self.chat.id:
                await self.show_chat(Chat())
            else:
                self.refresh_chats()

        self.push_screen(Dialog("Sohbeti sil", Content(f"“{clean(chat.title)}” kalıcı olarak silinsin mi?"), confirm="Sil"), answered)

    def on_chat_list_delete(self, event: ChatList.Delete) -> None:
        self.delete_chat(self.store.load(event.chat_id))

    def refresh_chats(self) -> None:
        self.query_one(ChatList).fill(self.store.all(), self.chat.id)

    # Kısayollar

    async def action_new_chat(self) -> None:
        if not self.busy():
            await self.show_chat(Chat())

    def action_toggle_list(self) -> None:
        self.show_list(not self.query_one("#sidebar").display)

    def show_list(self, visible: bool) -> None:
        sidebar = self.query_one("#sidebar")
        if not visible and sidebar.has_focus_within:
            self.query_one(Composer).focus()
        sidebar.display = visible
        if visible and self.narrow:  # yazı kutusunu örter
            self.query_one(ChatList).focus()

    def on_resize(self, event: Resize) -> None:
        """Sohbet listesi geniş terminalde yanda durur, dar terminalde kapanır ve istenince konuşmanın üstüne açılır."""
        self.screen_stack[0].set_class(event.size.height < TALL_ENOUGH_FOR_HEADER, "-short")
        narrow = event.size.width < WIDE_ENOUGH_FOR_LIST
        if narrow != self.narrow:
            self.narrow = narrow
            self.screen_stack[0].set_class(narrow, "-narrow")
            self.show_list(not narrow)

    async def action_toggle_part(self, name: str) -> None:
        """Son sorgunun SQL'ini ya da tablosunu açar, açıksa kapatır."""
        queried = [answer for answer in self.query(Answer) if answer.turn["sql"]]
        if queried and queried[-1].query(f"Button.{name}"):
            await queried[-1].toggle(name)
        else:
            self.tell("Son cevabın gösterilecek bir tablosu yok." if queried else "Bu sohbette henüz bir sorgu çalışmadı.")

    def action_copy_last(self) -> None:
        self.copy(self.last_turn(), "")

    def check_action(self, action: str, parameters: tuple) -> bool:
        if action in CHAT_ACTIONS and isinstance(self.screen, Dialog):
            return False
        return action != "cancel" or self.thinking is not None and not self.query_one("#menu").display

    async def action_cancel(self) -> None:
        self.running.conn.interrupt()  # çalışan sorgu varsa durur
        with self.batch_update():
            await self.stop_waiting()
            await self.say("Soru iptal edildi.", "note")

    def action_back(self) -> None:
        if self.narrow:
            self.show_list(False)
        self.query_one(Composer).focus()

    async def action_interrupt(self) -> None:
        if self.thinking:
            await self.action_cancel()
        elif time.monotonic() - self.interrupted_at < 2:
            self.exit()
        else:
            self.interrupted_at = time.monotonic()
            self.query_one(Composer).text = ""
            self.tell("Çıkmak için Ctrl+C'ye bir daha basın.")

    def action_scroll_page(self, direction: int) -> None:
        conversation = self.query_one(Conversation)
        conversation.scroll_relative(y=direction * max(1, conversation.size.height - 2))

    # Yardımcılar

    def busy(self) -> bool:
        if self.thinking:
            self.tell("Önce bu cevap gelsin ya da Esc ile iptal edin.")
        return self.thinking is not None

    def last_turn(self) -> dict | None:
        return self.chat.turns[-1] if self.chat.turns else None

    def copy(self, turn: dict | None, part: str) -> None:
        """part: boşsa cevap, 'sql' ya da 'tablo'. Tablo sekmeyle ayrılır, Excel'e doğrudan yapışır."""
        if not turn or part in ("sql", "tablo") and not turn["sql"]:
            self.tell("Kopyalanacak bir şey yok.")
            return
        if part == "sql":
            text = break_lines(clean(turn["sql"]))
        elif part == "tablo":
            text = "\n".join("\t".join(map(one_line, row)) for row in [turn["columns"], *as_text(turn["rows"])])
        else:
            text = clean(turn["answer"])
        self.copy_to_clipboard(text)
        self.tell({"sql": "SQL kopyalandı.", "tablo": "Tablo kopyalandı."}.get(part, "Cevap kopyalandı."))

    def copy_to_clipboard(self, text: str) -> None:
        super().copy_to_clipboard(text)
        if shutil.which("pbcopy"):  # macOS Terminal, Textual'ın kullandığı kopyalama kodunu tanımaz
            try:
                subprocess.run(["pbcopy"], input=text.encode("utf-8", "replace"), env={**os.environ, "LC_ALL": "en_US.UTF-8"}, timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass  # terminalin kendi yolu (OSC 52) zaten denendi

    def show_help(self) -> None:
        rows = [*COMMANDS.items(), ("", ""), *SHORTCUTS.items()]
        text = Content("\n").join(Content.assemble((f"{name:<12}", "$primary"), help_text) for name, help_text in rows)
        self.push_screen(Dialog("Komutlar ve kısayollar", text))

    async def say(self, text: str, kind: str) -> None:
        """Konuşmanın içine yazar: 'note' ya da 'error'."""
        await self.query_one(Conversation).mount(Static(Content(clean(text)), classes=kind))
        self.scroll_to_end()

    def scroll_to_question(self) -> None:
        """Son soruyu en üste getirir. Ekrana sığmayan cevap sonundan değil başından okunur."""
        question = self.query(Question).last()
        self.query_one(Conversation).show(lambda regions, view: regions[question].y)

    def scroll_to_end(self) -> None:
        self.query_one(Conversation).show(lambda regions, view: float("inf"))

    def tell(self, text: str, severity: str = "information") -> None:
        """Köşede kısa süre görünen bildirim."""
        self.notify(clean(text), severity=severity, timeout=4, markup=False)
