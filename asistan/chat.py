"""Sohbet ekranı: python ask.py --db ecommerce_dev.db --chat

Yalnızca ekran ve komutlar buradadır. Soru cevaplama pipeline.py, kayıt chat_store.py içindedir.
"""

import re
from datetime import datetime
from itertools import groupby
from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion
from rich.console import Console
from rich.measure import Measurement
from rich.padding import Padding
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from .catalog import fold
from .chat_store import Chat, ChatStore
from .cost import Meter, describe
from .llm import LLMError
from .output import clean
from .pipeline import Assistant, format_number

COMMANDS = {
    "/sql": "son çalışan SQL sorgusunu gösterir",
    "/tablo": "son sorgunun bütün satırlarını tablo olarak gösterir",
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


class ChatScreen:
    def __init__(self, assistant: Assistant, db_path: str, console: Console | None = None, read=None):
        self.assistant, self.db_name = assistant, Path(db_path).name
        self.console, self.read = console or Console(highlight=False), read or terminal_reader()
        self.store = ChatStore(db_path)
        self.chat = Chat()
        self.listed: list[Chat] = []  # ekrandaki liste. Numaralar hep buna göredir, arada sıra değişse de kaymaz

    def run(self) -> int:
        self.show_welcome()
        while True:
            try:
                text = self.read("\n› ").strip()
                if text.startswith("/"):
                    if self.command(text) == "exit":
                        break
                elif text:
                    self.ask(text)
            except KeyboardInterrupt:
                self.note("Çıkmak için /cikis yazın ya da Ctrl+D'ye basın.")
            except EOFError:
                break
        self.note("Görüşmek üzere.")
        return 0

    def ask(self, question: str) -> None:
        meter = Meter(self.assistant.llm)
        try:
            with self.console.status("Soru inceleniyor…", spinner="dots") as status:
                result = self.assistant.ask(question, self.chat.history(), lambda step: status.update(f"{step}…"))
        except KeyboardInterrupt:  # program değil, yalnızca bu soru durur
            self.note("Soru iptal edildi.")
            return
        except LLMError as error:
            self.error(str(error))
            return
        try:
            self.store.add(self.chat, question, result, meter.read())
        except OSError as error:
            self.error(f"Sohbet diske yazılamadı, yalnızca bu pencerede sürüyor: {error}")
        self.show_turn(self.chat.turns[-1])

    # Komutlar

    def command(self, text: str) -> str | None:
        name, _, argument = text.partition(" ")
        match fold(name):  # /geçmiş, /GECMIS ve /gecmis aynıdır
            case "/sql":
                self.show_sql()
            case "/tablo":
                self.show_rows()
            case "/yeni":
                self.chat = Chat()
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
        if not (picked := self.pick(number, "/ac")):
            return
        if not (chat := self.store.load(picked.id)):  # liste eskimiş olabilir, dosyanın son hali okunur
            self.error("Bu sohbet artık yok, silinmiş olabilir.")
            return
        self.chat = chat
        self.note(f"“{chat.title}” açıldı, {len(chat.turns)} soru hatırlanıyor.")
        for turn in chat.turns[-TURNS_SHOWN_ON_OPEN:]:
            self.console.print(Text(f"\n› {clean(turn['question'])}", style="cyan"))
            self.show_turn(turn)

    def delete_chat(self, number: str) -> None:
        if not (chat := self.pick(number, "/sil")):
            return
        try:
            answer = self.read(f"“{clean(chat.title)}” kalıcı olarak silinsin mi? (e/h) ")
        except (KeyboardInterrupt, EOFError):
            answer = ""
        if fold(answer) not in ("e", "evet"):
            self.note("Silinmedi.")
            return
        try:
            self.store.delete(chat.id)
        except OSError as error:
            self.error(f"Silinemedi: {error}")
            return
        self.listed = []
        if chat.id == self.chat.id:
            self.chat = Chat()
        self.note("Sohbet silindi.")

    def pick(self, number: str, command: str) -> Chat | None:
        if not self.listed:
            self.show_chats()
            if self.listed:
                self.note(f"Numarayla seçin, örneğin {command} 1")
            return None
        chat = {str(i): chat for i, chat in enumerate(self.listed, start=1)}.get(number.strip())
        if not chat:
            self.error(f"1 ile {len(self.listed)} arasında bir numara yazın, örneğin {command} 1")
        return chat

    # Ekran

    def show_welcome(self) -> None:
        catalog, saved = self.assistant.catalog, len(self.store.all())
        lines = [Text("Sorunuzu Türkçe yazın. Önceki sorulara gönderme yapabilirsiniz: “peki nisan?”"),
                 Text(f"{self.db_name} · siparişler {day(catalog.first_order)} – {day(catalog.last_order)}", style="dim"),
                 Text("/yardim komutları gösterir" + (f" · /gecmis: {saved} kayıtlı sohbet" if saved else ""), style="dim")]
        self.console.print(Panel(Text("\n").join(lines), title="[bold]Kuzey Market Veri Asistanı[/]",
                                 title_align="left", border_style="cyan", padding=(1, 2), expand=False))

    def show_help(self) -> None:
        table = Table.grid(padding=(0, 3))
        for name, help_text in COMMANDS.items():
            table.add_row(Text(name, style="cyan"), help_text)
        self.show(table)

    def show_turn(self, turn: dict) -> None:
        body, _, assumption = clean(turn["answer"]).replace("**", "").partition("\nVarsayım: ")
        for is_table, lines in groupby(body.split("\n"), lambda line: line.strip().startswith("|")):
            lines = list(lines)
            cells = [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in lines]
            if is_table and len(cells) > 2 and len({len(row) for row in cells}) == 1:  # model tabloyu | ad | değer | biçiminde yazar
                self.show_table(cells[0], [row for row in cells[1:] if not re.fullmatch(r"[-: ]*", "".join(row))])
            else:
                self.show(Text(re.sub(r"^- ", "• ", "\n".join(lines).strip("\n"), flags=re.MULTILINE)))
        if assumption:
            self.show(Text(f"Varsayım: {assumption}", style="italic dim"))
        rows = turn["rows"] or []
        self.note(describe(turn) + (" · /sql" if turn["sql"] else "") + (f" · /tablo ({len(rows)} satır)" if rows else ""))

    def show_sql(self) -> None:
        if turn := self.last_query():
            sql = break_lines(clean(turn["sql"]))
            # ansi_dark terminalin kendi renklerini kullanır, açık temada da okunur
            self.show(Syntax(sql, "sql", theme="ansi_dark", word_wrap=True, background_color="default"))

    def show_rows(self) -> None:
        if not (turn := self.last_query()):
            return
        if turn["rows"]:
            self.show_table([clean(name) for name in turn["columns"]],
                            [["yok" if value is None else clean(str(format_number(value))) for value in row] for row in turn["rows"]])
        else:
            self.note("Son sorgu hiç satır döndürmedi.")

    def show_table(self, names: list[str], rows: list[list[str]]) -> None:
        table = Table(header_style="bold", border_style="dim")
        for name, values in zip(names, zip(*rows) if rows else [()] * len(names)):
            numeric = all(re.fullmatch(r"-?%?\d[\d.,]*( TL)?|yok", value) for value in values)
            table.add_column(Text(name), justify="right" if numeric else "left", no_wrap=numeric, overflow="fold",
                             min_width=max(map(len, [name, *values])) if numeric else None)
        for row in rows:
            table.add_row(*map(Text, row))
        if Measurement.get(self.console, self.console.options.update(width=1000), table).minimum > self.console.width - 4:
            # Sığmayan tablo sayıları bölerdi, bu yüzden her satır alt alta yazılır.
            table = Text("\n\n".join("\n".join(f"{name}: {value}" for name, value in zip(names, row)) for row in rows))
        self.show(table)

    def last_query(self) -> dict | None:
        for turn in reversed(self.chat.turns):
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
            current = " (açık)" if chat.id == self.chat.id else ""
            table.add_row(Text(str(number), style="cyan"), Text(clean(chat.title) + current),
                          Text(f"{len(chat.turns)} soru · {day(chat.turns[-1]['time'], with_time=True)}", style="dim"))
        self.show(table)

    def note(self, text: str) -> None:
        self.show(Text(clean(text), style="dim"))

    def error(self, text: str) -> None:
        self.show(Text(clean(text), style="red"))

    def show(self, content) -> None:
        self.console.print(Padding(content, (1, 2, 0, 2)))


def break_lines(sql: str) -> str:
    """Tek satırlık sorguyu okunur satırlara böler. Tırnak içindeki metne dokunmaz."""
    return re.sub(rf"""('[^']*'|"[^"]*")|\s+(?={SQL_LINE_STARTS})""", lambda match: match[1] or "\n", sql)


def day(timestamp: str, with_time: bool = False) -> str:
    try:
        return datetime.fromisoformat(timestamp).strftime("%d.%m.%Y %H:%M" if with_time else "%d.%m.%Y")
    except ValueError:  # siparişi olmayan veritabanında tarih "yok" gelir
        return timestamp
