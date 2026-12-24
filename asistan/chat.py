"""Sohbet arayüzü: python ask.py --db ecommerce_dev.db --chat

Yalnızca ekran ve komutlar buradadır. Soru cevaplama pipeline.py, kayıt chat_store.py içindedir.
"""

import re
import unicodedata
from datetime import datetime
from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion
from rich.console import Console
from rich.markdown import Markdown
from rich.measure import Measurement
from rich.padding import Padding
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from .catalog import fold
from .chat_store import ChatStore, history_of
from .cost import Meter, describe
from .llm import LLMError
from .pipeline import Assistant, format_number

COMMANDS = {
    "/sql": "son cevabın SQL sorgusunu gösterir",
    "/tablo": "son cevabın bütün satırlarını tablo olarak gösterir",
    "/yeni": "yeni bir sohbet başlatır",
    "/gecmis": "kayıtlı sohbetleri listeler",
    "/ac": "listedeki bir sohbeti açar ve sürdürür: /ac 2",
    "/sil": "listedeki bir sohbeti siler: /sil 2",
    "/yardim": "bu listeyi gösterir",
    "/cikis": "çıkar (Ctrl+D de olur)",
}
TURNS_SHOWN_ON_OPEN = 3
SQL_LINE_STARTS = r"(?:FROM|WHERE|GROUP BY|HAVING|ORDER BY|LIMIT|UNION|(?:LEFT |INNER |CROSS )?JOIN)\b"


class CommandCompleter(Completer):
    def get_completions(self, document, _event):
        typed = document.text_before_cursor
        if typed.startswith("/") and " " not in typed:
            for name, help_text in COMMANDS.items():
                if name.startswith(fold(typed)):
                    yield Completion(name, start_position=-len(typed), display_meta=help_text)


def terminal_reader():
    """Yukarı ok önceki soruları getirir, çok satırlı yapıştırma tek soru sayılır, / komutları tamamlar."""
    session = PromptSession(completer=CommandCompleter())
    return lambda prompt: session.prompt([("bold ansicyan", prompt)])


class Chat:
    def __init__(self, assistant: Assistant, db_path: str, console: Console | None = None, read=None):
        self.assistant, self.db_name = assistant, Path(db_path).name
        self.console, self.read = console or Console(highlight=False), read or terminal_reader()
        self.store = ChatStore(db_path)
        self.chat = self.store.new()
        self.listed: list[dict] = []  # ekranda görünen liste. Numaralar hep buna göredir, arada sıra değişse de kaymaz

    def run(self) -> int:
        self.show_welcome()
        while True:
            try:
                text = self.read("\n› ").strip()
            except KeyboardInterrupt:
                self.note("Çıkmak için /cikis yazın ya da Ctrl+D'ye basın.")
                continue
            except EOFError:
                break
            if not text:
                continue
            if text.startswith("/"):
                if self.command(text) == "exit":
                    break
            else:
                self.ask(text)
        self.note("Görüşmek üzere.")
        return 0

    def ask(self, question: str) -> None:
        meter = Meter(self.assistant.llm)
        try:
            with self.console.status("Soru inceleniyor…", spinner="dots") as status:
                result = self.assistant.ask(question, history_of(self.chat), lambda step: status.update(f"{step}…"))
        except KeyboardInterrupt:  # program değil, yalnızca bu soru durur
            self.note("Soru iptal edildi.")
            return
        except LLMError as error:
            self.error(str(error))
            return
        measurement = meter.read()
        try:
            turn = self.store.add(self.chat, question, result, measurement)
        except OSError as error:
            turn = self.chat["turns"][-1]
            self.error(f"Sohbet diske yazılamadı, bu oturumda sürüyor: {error}")
        self.show_turn(turn)

    # Komutlar

    def command(self, text: str) -> str | None:
        name, _, argument = text.partition(" ")
        match fold(name):  # /geçmiş, /GECMIS ve /gecmis aynıdır
            case "/sql":
                self.show_sql()
            case "/tablo":
                self.show_table()
            case "/yeni":
                self.chat = self.store.new()
                self.note("Yeni sohbet. Önceki konuşma artık hatırlanmıyor, /gecmis ile dönebilirsiniz.")
            case "/gecmis":
                self.show_chats()
            case "/ac":
                self.open_chat(argument)
            case "/sil":
                self.delete_chat(argument)
            case "/yardim":
                self.show_help()
            case "/cikis":
                return "exit"
            case _:
                self.error(f"{name} diye bir komut yok. /yardim komutları listeler.")
        return None

    def open_chat(self, number: str) -> None:
        if chat := self.pick(number, "/ac"):
            self.chat = chat
            turns = chat["turns"]
            self.note(f"“{chat['title']}” açıldı, {len(turns)} soru hatırlanıyor.")
            for turn in turns[-TURNS_SHOWN_ON_OPEN:]:
                self.console.print(Text(f"\n› {clean(turn['question'])}", style="cyan"))
                self.show_turn(turn)

    def delete_chat(self, number: str) -> None:
        if not (chat := self.pick(number, "/sil")):
            return
        try:
            answer = self.read(f"“{clean(chat['title'])}” kalıcı olarak silinsin mi? (e/h) ")
        except (KeyboardInterrupt, EOFError):
            answer = ""
        if fold(answer) not in ("e", "evet"):
            self.note("Silinmedi.")
            return
        self.store.delete(chat)
        self.listed = []
        if chat["id"] == self.chat["id"]:
            self.chat = self.store.new()
        self.note("Sohbet silindi.")

    def pick(self, number: str, command: str) -> dict | None:
        if not self.listed:
            self.show_chats()
            if self.listed:
                self.note(f"Numarayla seçin, örneğin {command} 1")
            return None
        if number.strip().isdecimal() and 1 <= int(number) <= len(self.listed):
            return self.listed[int(number) - 1]
        self.error(f"1 ile {len(self.listed)} arasında bir numara yazın, örneğin {command} 1")
        return None

    # Ekran

    def show_welcome(self) -> None:
        catalog = self.assistant.catalog
        lines = [Text("Sorunuzu Türkçe yazın. Önceki sorulara gönderme yapabilirsiniz: “peki nisan?”"),
                 Text(f"{self.db_name} · siparişler {day(catalog.first_order)} – {day(catalog.last_order)}", style="dim")]
        saved = len(self.store.all())
        lines.append(Text("/yardim komutları gösterir" + (f" · /gecmis: {saved} kayıtlı sohbet" if saved else ""), style="dim"))
        self.console.print(Panel(Text("\n").join(lines), title="[bold]Kuzey Market Veri Asistanı[/]",
                                 title_align="left", border_style="cyan", padding=(1, 2), expand=False))

    def show_help(self) -> None:
        table = Table.grid(padding=(0, 3))
        for name, help_text in COMMANDS.items():
            table.add_row(Text(name, style="cyan"), help_text)
        self.console.print(Padding(table, (1, 2, 0, 2)))

    def show_turn(self, turn: dict) -> None:
        body, _, assumption = clean(turn["answer"]).partition("\nVarsayım: ")
        self.console.print(Padding(self.formatted(body), (1, 2, 0, 2)))
        if assumption:
            self.console.print(Padding(Text(f"Varsayım: {assumption}", style="italic dim"), (1, 2, 0, 2)))
        footer = describe(turn)
        if turn["sql"]:
            rows = len(turn["rows"])
            footer += f" · /sql · /tablo ({rows} satır)" if rows else " · /sql"
        self.console.print(Padding(Text(footer, style="dim"), (1, 2, 0, 2)))

    def formatted(self, body: str) -> Markdown | Text:
        """Listeleri ve tabloları biçimler. Dar ekranda tablo sayıları "3.038.0…" diye kesecekse metni olduğu gibi verir."""
        # Markdown tek satır sonunu yok sayar, iki boşluk onu korur. Bağlantılar adresiyle görünür, tıklanabilir yapılmaz.
        markdown = Markdown(body.replace("\n", "  \n"), hyperlinks=False)
        with self.console.capture() as shown:
            self.console.print(Padding(markdown, (0, 2)))
        return markdown if shown.get().count("…") <= body.count("…") else Text(body)

    def show_sql(self) -> None:
        if turn := self.last_query():
            self.console.print(Padding(Syntax(break_lines(clean(turn["sql"])), "sql", word_wrap=True, background_color="default"), (1, 2, 0, 2)))

    def show_table(self) -> None:
        if not (turn := self.last_query()):
            return
        if not turn["rows"]:
            self.note("Son sorgu hiç satır döndürmedi.")
            return
        names = [clean(name) for name in turn["columns"]]
        rows = [["yok" if value is None else clean(str(format_number(value))) for value in row] for row in turn["rows"]]
        table = Table(header_style="bold", border_style="dim")
        for index, name in enumerate(names):
            numeric = all(isinstance(row[index], (int, float, type(None))) for row in turn["rows"])
            table.add_column(Text(name), justify="right" if numeric else "left", no_wrap=numeric, overflow="fold")
        for row in rows:
            table.add_row(*map(Text, row))
        if Measurement.get(self.console, self.console.options.update(width=1000), table).minimum > self.console.width - 4:
            # Sığmayan tablo sayıları bölerdi, bu yüzden her satır alt alta yazılır.
            table = Text("\n\n".join("\n".join(f"{name}: {value}" for name, value in zip(names, row)) for row in rows))
        self.console.print(Padding(table, (1, 2, 0, 2)))

    def last_query(self) -> dict | None:
        for turn in reversed(self.chat["turns"]):
            if turn["sql"]:
                return turn
        self.note("Bu sohbette henüz bir sorgu çalışmadı.")
        return None

    def show_chats(self) -> None:
        self.listed = self.store.all()
        if not self.listed:
            self.note("Bu veritabanıyla kayıtlı sohbet yok.")
            return
        table = Table.grid(padding=(0, 3))
        for number, chat in enumerate(self.listed, start=1):
            current = " (açık)" if chat["id"] == self.chat["id"] else ""
            table.add_row(Text(str(number), style="cyan"), Text(clean(chat["title"]) + current),
                          Text(f"{len(chat['turns'])} soru · {day(chat['updated'], with_time=True)}", style="dim"))
        self.console.print(Padding(table, (1, 2, 0, 2)))

    def note(self, text: str) -> None:
        self.console.print(Padding(Text(clean(text), style="dim"), (1, 2, 0, 2)))

    def error(self, text: str) -> None:
        self.console.print(Padding(Text(clean(text), style="red"), (1, 2, 0, 2)))


def clean(text: str) -> str:
    """Terminali yöneten görünmez karakterleri atar. Veritabanındaki bir metin ekranı silemez, renk ya da başlık değiştiremez."""
    return "".join(char for char in text.replace("\t", " ") if char == "\n" or unicodedata.category(char) not in ("Cc", "Cf"))


def break_lines(sql: str) -> str:
    """Tek satırlık sorguyu okunur satırlara böler. Tırnak içindeki metne dokunmaz."""
    return re.sub(rf"""('[^']*'|"[^"]*")|\s+(?={SQL_LINE_STARTS})""", lambda match: match[1] or "\n", sql)


def day(timestamp: str, with_time: bool = False) -> str:
    try:
        return datetime.fromisoformat(timestamp).strftime("%d.%m.%Y %H:%M" if with_time else "%d.%m.%Y")
    except ValueError:  # siparişi olmayan veritabanında tarih "yok" gelir
        return timestamp
