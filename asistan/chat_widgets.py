"""Sohbet ekranının parçaları. Hepsi yalnızca gösterir ve tuşları iletir, karar chat.py içindedir.

Modelden ya da veritabanından gelen metin hep `clean` ile temizlenir ve Content ya da Text olarak verilir.
Düz str verilseydi Textual köşeli parantezleri biçim komutu sayardı.
"""

import re
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from itertools import groupby

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.color import Gradient
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.events import Idle
from textual.geometry import Region, Size, clamp
from textual.highlight import highlight
from textual.message import Message
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import Button, DataTable, OptionList, Static, TextArea
from textual.widgets.option_list import Option

from .catalog import fold
from .chat_store import Chat
from .cost import describe
from .output import clean
from .pipeline import format_number

LOGO = "█▄▀ █ █ ▀█ █▀▀ █▄█\n█ █ █▄█ █▄ ██▄  █ "
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
SUGGESTIONS = ["En çok satan 5 ürün hangisi?", "Aylara göre ciro nasıl değişti?", "İade oranı en yüksek kategori hangisi?"]
SQL_LINE_STARTS = r"(?:FROM|WHERE|GROUP BY|HAVING|ORDER BY|LIMIT|UNION|(?:LEFT |INNER |CROSS )?JOIN)\b"


class Composer(TextArea):
    """Yazı kutusu. Enter gönderir, çok satırlı yapıştırma tek soru sayılır, yukarı ok önceki soruları getirir."""

    class Submitted(Message):
        def __init__(self, text: str):
            super().__init__()
            self.text = text

    def __init__(self, commands: dict[str, str]):
        super().__init__(placeholder="Sorunuzu yazın, komutlar için /", highlight_cursor_line=False, id="composer")
        self.commands = commands
        self.past: list[str] = []  # bu sohbette sorulanlar
        self.position = 0  # past içinde neredeyiz, len(past) yazılmakta olan metindir
        self.draft = ""

    @property
    def menu(self) -> OptionList:
        return self.screen.query_one("#menu", OptionList)

    def on_text_area_changed(self) -> None:
        self.update_menu()

    def update_menu(self) -> None:
        typed = fold(self.text)
        matches = [name for name in self.commands if name.startswith(typed)] if re.fullmatch(r"/\S*", self.text) else []
        if matches == [option.id for option in self.menu.options]:
            return
        self.menu.set_options(Option(Content.assemble((f"{name:<12}", "$primary"), (self.commands[name], "$muted")), name) for name in matches)
        self.menu.highlighted = 0 if matches else None
        self.menu.display = bool(matches)

    async def _on_key(self, event) -> None:
        self.update_menu()  # hızlı yazınca değişiklik bildirimi tuştan sonra gelir, Enter eski listeden seçmesin
        key = event.key
        if self.menu.display and key in ("up", "down", "tab", "enter", "escape"):
            if key == "escape":
                self.menu.display = False
            elif key in ("up", "down"):
                self.menu.action_cursor_up() if key == "up" else self.menu.action_cursor_down()
            else:
                self.pick(self.menu.highlighted_option.id, run=key == "enter")
        elif key == "enter":
            self.submit()
        elif key in ("shift+enter", "alt+enter", "ctrl+j"):
            self.insert("\n")
        elif key == "up" and self.cursor_at_first_line and self.position > 0:
            self.recall(self.position - 1)
        elif key == "down" and self.cursor_at_last_line and self.position < len(self.past):
            self.recall(self.position + 1)
        elif key == "ctrl+d" and not self.text:  # doluyken imleçten sonraki harfi siler
            self.app.exit()
        else:
            return  # olağan yazma, TextArea halleder
        event.stop()
        event.prevent_default()

    def pick(self, command: str, run: bool) -> None:
        self.replace_text(command)
        if run:
            self.submit()

    def submit(self) -> None:
        text, self.text = self.text.strip(), ""  # kutu hemen boşalır, ikinci bir Enter aynı metni göndermez
        if text:
            self.post_message(self.Submitted(text))

    def recall(self, position: int) -> None:
        if self.position == len(self.past):
            self.draft = self.text
        self.position = position
        self.replace_text(self.past[position] if position < len(self.past) else self.draft)

    async def _on_paste(self, event) -> None:
        event.text = clean(event.text)  # yazı kutusu metni olduğu gibi basar, gerisini TextArea yapar

    def replace_text(self, text: str) -> None:
        self.text = clean(text)
        self.move_cursor(self.document.end)

    def set_past(self, questions: list[str]) -> None:
        self.past, self.position = questions, len(questions)


class ChatList(OptionList):
    """Kayıtlı sohbetler, güne göre gruplu."""

    FOCUS_ON_CLICK = False

    BINDINGS = [Binding("d,delete,backspace", "delete", "Sil", key_display="d")]

    class Delete(Message):
        def __init__(self, chat_id: str):
            super().__init__()
            self.chat_id = chat_id

    def action_delete(self) -> None:
        if self.highlighted_option:
            self.post_message(self.Delete(self.highlighted_option.id))

    def fill(self, chats: list[Chat], current: str) -> None:
        options, selected = [], None
        for group, members in groupby(chats, lambda chat: day_group(chat.turns[-1]["time"])):
            options.append(Option(Content.styled(f"\n{group}" if options else group, "$muted"), disabled=True))
            for chat in members:
                if chat.id == current:
                    selected = len(options)
                marker = ("▌ ", "$primary") if chat.id == current else "  "
                options.append(Option(Content.assemble(marker, one_line(chat.title)), chat.id))
        self.set_options(options or [Option(Content.styled("Henüz sohbet yok", "$muted"), disabled=True)])
        self.highlighted = selected


class Welcome(Vertical):
    """Boş sohbetin karşılama ekranı."""

    def compose(self) -> ComposeResult:
        yield Static(gradient(LOGO), id="logo")
        yield Static("Verinize Türkçe soru sorun.", id="tagline")
        yield OptionList(*(Option(Content.assemble(("›  ", "$primary"), text)) for text in SUGGESTIONS), id="suggestions")


class Question(Static):
    def __init__(self, text: str):
        super().__init__(Content(clean(text)))


class Thinking(Static):
    """Cevap beklenirken aşamayı ve geçen süreyi gösterir."""

    def on_mount(self) -> None:
        self.step, self.started = "Soru inceleniyor", time.monotonic()
        self.set_interval(0.1, self.tick)
        self.tick()

    def tick(self) -> None:
        seconds = time.monotonic() - self.started
        self.update(Content.assemble((SPINNER[int(seconds * 10) % len(SPINNER)], "$primary"), f" {self.step}…",
                                     (f"  {seconds:.0f} sn", "$muted")))


class Conversation(VerticalScroll):
    """Soru ve cevapların aktığı alan.

    Textual yeni yerleşimi önce çizer, kaydırmayı sonraki karede yapar, içerik göz önünde zıplar. Burada kaydırma
    yerleşim hesaplanırken verilir ve ikisi aynı karede görünür.
    """

    def __init__(self):
        super().__init__(id="conversation", can_focus=False)
        self.position: Callable[[dict[Widget, Region], int], float] | None = None  # istenen yer, kullanıcı kaydırana kadar
        self.placed_at = 0.0

    def show(self, position: Callable[[dict[Widget, Region], int], float] | None) -> None:
        """position: parçaların yerleri ve görünen yükseklik verilince en üste gelecek satırı döndürür."""
        self.position, self.placed_at = position, self.scroll_y
        self.refresh(layout=True)

    @property
    def moved_by_user(self) -> bool:
        return self.position is None or self.scroll_y != self.placed_at

    def arrange(self, size: Size, optimal: bool = False):
        result = super().arrange(size, optimal)
        if self.moved_by_user:
            self.position = None
        top = self.position({place.widget: place.region for place in result.placements}, size.height) if self.position else self.scroll_y
        top = clamp(top, 0, max(0, result.total_region.bottom - size.height))
        self.placed_at = top  # aşağıdaki satırlar yerleşimi yeniden hesaplatabilir, kendi kaydırmamızı kullanıcınınki sanmayalım
        if top != self.scroll_y:
            self.set_reactive(Widget.scroll_y, top)
            self.set_reactive(Widget.scroll_target_y, top)
            self.vertical_scrollbar.position = top
        return result


class PartButton(Button):
    FOCUS_ON_CLICK = False  # tıkladıktan sonra yazılanlar yine yazı kutusuna gitsin


class Answer(Vertical):
    """Bir cevap: metin, varsayım, süre ve maliyet. SQL ve bütün satırlar yalnızca istenince açılır."""

    def __init__(self, turn: dict):
        super().__init__()
        self.turn = turn

    def compose(self) -> ComposeResult:
        body, _, assumption = clean(self.turn["answer"]).replace("**", "").partition("\nVarsayım: ")
        for names, rows, text in split_tables(body):
            yield ResultTable(names, rows) if names else Static(Content(text))
        if assumption:
            yield Static(Content.assemble(("Varsayım  ", "bold"), assumption), classes="assumption")
        if self.turn["sql"]:
            with Horizontal(classes="actions"):
                yield PartButton("▸ SQL", compact=True, classes="sql")
                if len(self.turn["rows"]) > 1:  # tek satırı cevap zaten söyler
                    yield PartButton("▸ Tablo", compact=True, classes="table")
        yield Static(Content(describe(self.turn)), classes="measurement")

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        await self.toggle("sql" if event.button.has_class("sql") else "table")

    async def toggle(self, name: str) -> None:
        """SQL'i ya da tabloyu açar, açıksa kapatır."""
        button, opened = self.query_one(f"Button.{name}", Button), self.query(f".{name}-panel")
        conversation = self.query_ancestor(Conversation)
        panel, top = self.panel(name), conversation.scroll_y

        def panel_visible(regions: dict[Widget, Region], view: int) -> float:
            """Gerektiği kadar kaydırır. Panel ekrandan uzunsa başı ve üstündeki düğmeler görünür."""
            answer = regions[self]
            inside = {place.widget: place.region for place in self.arrange(answer.shrink(self.styles.gutter).size).placements}
            return min(max(top, answer.bottom - view), answer.y + inside[self.query_one(".actions")].y)

        with self.app.batch_update():
            if opened:
                await opened.remove()
            else:
                await self.mount(panel)
            button.label = ("▸" if opened else "▾") + str(button.label)[1:]
            conversation.show(None if opened else panel_visible)

    def panel(self, name: str):
        if name == "sql":
            return Static(highlight(break_lines(clean(self.turn["sql"])), language="sql"), classes="sql-panel")
        return ResultTable(self.turn["columns"], as_text(self.turn["rows"]), classes="table-panel")


class ResultTable(DataTable):
    """Sığmayan tablo kendi içinde kayar, sayılar bölünmez."""

    FOCUS_ON_CLICK = False

    def __init__(self, names: list[str], rows: list[list[str]], classes: str = ""):
        super().__init__(cursor_type="none", zebra_stripes=True, classes=classes)
        columns = list(zip(*rows)) or [()] * len(names)
        sides = ["right" if all(re.fullmatch(r"-?%?\d[\d.,]*( TL)?|yok", value) for value in column) else "left" for column in columns]
        for name, side in zip(names, sides):
            self.add_column(Text(one_line(name), justify=side))
        for row in rows:
            self.add_row(*(Text(one_line(value), justify=side) for value, side in zip(row, sides)))

    async def on_mount(self) -> None:
        await self._on_idle(Idle())  # boyunu şimdi hesaplar. Yoksa ilk karede boş çizilir, dolunca altındakiler zıplar


class Dialog(ModalScreen[bool]):
    """Ortada açılan pencere. Onay istenirse True ya da False döner, istenmezse yalnızca kapanır."""

    BINDINGS = [Binding("escape,h", "dismiss(False)"), Binding("e", "confirm")]

    def __init__(self, title: str, text: Content, confirm: str | None = None):
        super().__init__()
        self.heading, self.text, self.confirm = title, text, confirm

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="dialog") as box:
            box.border_title = self.heading
            yield Static(self.text)
            with Horizontal():
                yield Button("Vazgeç" if self.confirm else "Kapat", compact=True, id="no")
                if self.confirm:
                    yield Button(self.confirm, compact=True, id="yes")

    def on_mount(self) -> None:
        self.query_one("#no").focus(scroll_visible=False)  # kısa terminalde neyin silineceği görünsün

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")

    def action_confirm(self) -> None:
        if self.confirm:
            self.dismiss(True)


def gradient(text: str) -> Content:
    """Soldan sağa renk geçişi."""
    colors = Gradient.from_colors("#5eead4", "#7dd3fc", "#a5b4fc")
    width = max(map(len, text.split("\n")))
    return Content("\n").join(
        Content.assemble(*((char, colors.get_color(i / width).hex) for i, char in enumerate(line))) for line in text.split("\n"))


def split_tables(body: str):
    """Cevabı düz metin ve tablo parçalarına ayırır. Model tabloyu | ad | değer | biçiminde yazar. Parça: (adlar, satırlar, metin)"""
    for is_table, lines in groupby(body.split("\n"), lambda line: line.strip().startswith("|")):
        lines = list(lines)
        cells = [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in lines]
        if is_table and len(cells) > 2 and len({len(row) for row in cells}) == 1:
            has_separator = re.fullmatch(r"[-: ]+", "".join(cells[1]))
            yield cells[0], cells[2 if has_separator else 1:], ""
        elif text := "\n".join(lines).strip("\n"):
            yield None, None, re.sub(r"^- ", "• ", text, flags=re.MULTILINE)


def as_text(rows: list[list]) -> list[list[str]]:
    return [["yok" if value is None else str(format_number(value)) for value in row] for row in rows]


def one_line(text: str) -> str:
    return " ".join(clean(text).split())


def break_lines(sql: str) -> str:
    """Tek satırlık sorguyu okunur satırlara böler. Tırnak içindeki metne dokunmaz."""
    return re.sub(rf"""('[^']*'|"[^"]*")|\s+(?={SQL_LINE_STARTS})""", lambda match: match[1] or "\n", sql)


def day_group(timestamp: str) -> str:
    day = datetime.fromisoformat(timestamp).date()
    return {date.today(): "Bugün", date.today() - timedelta(days=1): "Dün"}.get(day, f"{day:%d.%m.%Y}")
