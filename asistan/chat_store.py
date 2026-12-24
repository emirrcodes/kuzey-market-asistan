"""Sohbetleri kullanıcının bilgisayarında saklar: ~/.kuzey-market/sohbetler/

Her sohbet bir dosya, her soru o dosyada bir JSON satırıdır. Yeni soru dosyanın sonuna eklenir, eski satırlar hiç
yeniden yazılmaz. Böylece aynı sohbet iki pencerede açıksa pencereler birbirinin sorularını silemez.

Dosyalarda sorular, cevaplar ve sonuç satırları (müşteri adları dahil) düz metin durur. Bu yüzden yalnızca sahibine
açıktırlar, `/sil` dosyayı gerçekten siler. Kullanıcının yazdığı e-posta adresi maskelenerek yazılır.
"""

import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .database import mask_emails
from .pipeline import Result, remember

DEFAULT_FOLDER = "~/.kuzey-market/sohbetler"
TITLE_LENGTH = 60
NOTHING = type(None)
FIELDS = {"db": str, "time": str, "question": str, "action": str, "answer": str, "sql": (str, NOTHING),
          "columns": (list, NOTHING), "rows": (list, NOTHING), "seconds": (int, float), "cost_usd": (int, float, NOTHING)}


@dataclass
class Chat:
    id: str = field(default_factory=lambda: f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}")
    turns: list[dict] = field(default_factory=list)

    @property
    def title(self) -> str:
        return " ".join(self.turns[0]["question"].split())[:TITLE_LENGTH]

    def history(self) -> list[dict]:
        """Modele gidecek geçmiş: sohbetin bütün turları."""
        history = []
        for turn in self.turns:
            history = remember(history, turn["question"], Result(turn["answer"], turn["action"], turn["sql"]))
        return history


class ChatStore:
    def __init__(self, db_path: str):
        self.folder = Path(os.environ.get("KUZEY_SOHBET_KLASORU") or DEFAULT_FOLDER).expanduser()
        self.db = str(Path(db_path).resolve())

    def add(self, chat: Chat, question: str, result: Result, measurement: dict) -> None:
        """Turu sohbete ekler ve hemen diske yazar. Program kapansa da biten sorular kaybolmaz."""
        turn = {"db": self.db, "time": datetime.now().isoformat(timespec="seconds"), "question": mask_emails(question),
                "action": result.action, "answer": result.answer, "sql": result.sql, "columns": result.columns,
                "rows": result.rows, **measurement}
        chat.turns.append(turn)
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(self._path(chat.id), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with open(descriptor, "ab") as file:
            file.write(f"\n{json.dumps(turn, ensure_ascii=False)}".encode("utf-8", "replace"))

    def load(self, chat_id: str) -> Chat | None:
        """Bozuk satırları atlar. Sohbet yoksa ya da başka bir veritabanına aitse None döner."""
        turns = []
        try:
            for line in self._path(chat_id).read_text("utf-8", errors="replace").split("\n"):
                try:
                    turn = json.loads(line)
                    datetime.fromisoformat(turn["time"])
                except (ValueError, TypeError, KeyError):
                    continue
                complete = all(isinstance(turn.get(name, ...), kind) for name, kind in FIELDS.items())
                if complete and turn["db"] == self.db:
                    turns.append(turn)
        except OSError:
            return None
        return Chat(chat_id, turns) if turns else None

    def all(self) -> list[Chat]:
        """Bu veritabanıyla yapılmış sohbetler, en son kullanılan başta."""
        chats = [chat for path in self.folder.glob("*.jsonl") if (chat := self.load(path.stem))]
        return sorted(chats, key=lambda chat: chat.turns[-1]["time"], reverse=True)

    def delete(self, chat_id: str) -> None:
        self._path(chat_id).unlink(missing_ok=True)

    def _path(self, chat_id: str) -> Path:
        return self.folder / f"{chat_id}.jsonl"
