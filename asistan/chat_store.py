"""Sohbetleri kullanıcının bilgisayarında saklar: ~/.kuzey-market/sohbetler/

Sorular, cevaplar ve sonuç satırları (müşteri adları dahil) düz JSON olarak durur. Bu yüzden klasör ve dosyalar
yalnızca sahibine açıktır, `/sil` dosyayı gerçekten siler. E-posta adresi hiçbir zaman yazılmaz.
"""

import json
import os
import uuid
from datetime import datetime
from pathlib import Path

from .database import mask_emails
from .files import save
from .pipeline import Result, remember

DEFAULT_FOLDER = "~/.kuzey-market/sohbetler"
TITLE_LENGTH = 60


class ChatStore:
    def __init__(self, db_path: str):
        self.folder = Path(os.environ.get("KUZEY_SOHBET_KLASORU") or DEFAULT_FOLDER).expanduser()
        self.db = str(Path(db_path).resolve())

    def new(self) -> dict:
        started = datetime.now()
        return {"id": f"{started:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}", "db": self.db, "title": "", "updated": "", "turns": []}

    def add(self, chat: dict, question: str, result: Result, measurement: dict) -> dict:
        """Sohbete bir tur ekler ve hemen diske yazar. Program kapansa da biten sorular kaybolmaz."""
        turn = {"question": mask_emails(question), "action": result.action, "answer": result.answer, "sql": result.sql,
                "columns": result.columns, "rows": result.rows, **measurement}
        chat["turns"].append(turn)
        chat["title"] = chat["title"] or " ".join(turn["question"].split())[:TITLE_LENGTH]
        chat["updated"] = datetime.now().isoformat(timespec="seconds")
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        save(chat, str(self._path(chat)), mode=0o600)
        return turn

    def all(self) -> list[dict]:
        """Bu veritabanıyla yapılmış sohbetler, en yenisi başta. Bozuk dosya atlanır, silinmez."""
        chats = []
        for path in self.folder.glob("*.json"):
            try:
                chat = json.loads(path.read_text("utf-8"))
                if chat["db"] == self.db and chat["turns"] and chat["id"] == path.stem:
                    history_of(chat)
                    chats.append(chat)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return sorted(chats, key=lambda chat: chat["updated"], reverse=True)

    def delete(self, chat: dict) -> None:
        self._path(chat).unlink(missing_ok=True)

    def _path(self, chat: dict) -> Path:
        return self.folder / f"{chat['id']}.json"


def history_of(chat: dict) -> list[dict]:
    """Modele gidecek geçmiş: sohbetin bütün turları."""
    history = []
    for turn in chat["turns"]:
        history = remember(history, turn["question"], Result(turn["answer"], turn["action"], turn["sql"]))
    return history
