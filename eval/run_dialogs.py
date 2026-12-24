#!/usr/bin/env python3
"""Tek soruları ve çok turlu konuşmaları asistana sorar, bütün konuşmayı kaydeder. Puanlamaz.

python eval/run_dialogs.py --items sorular.json --db dev=dev.db ikinci=ikinci.db --state durum.json

Asistan netleştirme sorusu sorarsa konuşma bekler ve <state>.bekleyen.json dosyasına yazılır. Sanal kullanıcının
yanıtları {"anahtar": "yanıt"} biçiminde --replies ile verilip komut yeniden çalıştırılınca kaldığı yerden sürer.
Senaryoda sorunun yanıtı zaten sonraki mesajsa ("answered_next": true) sanal kullanıcı araya girmez.
"""

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from asistan.output import save  # noqa: E402
from asistan.llm import LLM  # noqa: E402
from asistan.pipeline import Assistant, remember  # noqa: E402

MAX_REPLIES = 5  # testin emniyet freni: asistan durmadan soru sorarsa konuşma başarısız sayılır


def new_dialog(item: dict, db: str) -> dict:
    messages = [turn["user"] for turn in item["turns"]] if "turns" in item else [item["question"]]
    return {"key": f"{item['id']}@{db}", "id": item["id"], "db": db, "messages": messages,
            "answered_next": [bool(turn.get("answered_next")) for turn in item.get("turns", [{}])],
            "status": "devam", "next": messages[0], "turn": 0, "history": [], "steps": []}


def advance(dialog: dict, db_path: str, use_examples: bool) -> dict:
    """Konuşmayı bitene ya da asistan soru sorana kadar ilerletir."""
    llm = LLM()
    assistant = Assistant(db_path, llm, use_examples)
    try:
        while dialog["status"] == "devam":
            started, before = time.monotonic(), dict(llm.usage)
            result = assistant.ask(dialog["next"], dialog["history"])
            dialog["steps"].append({
                "turn": dialog["turn"], "user": dialog["next"], "action": result.action, "answer": result.answer,
                "sql": result.sql, "rows": result.rows, "sql_errors": result.errors,
                "seconds": round(time.monotonic() - started, 2),
                "usage": {name: llm.usage[name] - before[name] for name in before}})
            dialog["history"] = remember(dialog["history"], dialog["next"], result)
            if result.action == "clarify" and not dialog["answered_next"][dialog["turn"]]:
                asked = sum(step["turn"] == dialog["turn"] and step["action"] == "clarify" for step in dialog["steps"])
                dialog["status"] = "bekliyor" if asked <= MAX_REPLIES else "takildi"
            else:
                move_on(dialog)
    except Exception as error:  # tek konuşmanın hatası diğerlerini durdurmaz, komut yeniden çalıştırılınca denenir
        dialog["error"] = str(error)
    else:
        dialog.pop("error", None)
    finally:
        assistant.conn.close()
    return dialog


def move_on(dialog: dict) -> None:
    dialog["turn"] += 1
    if dialog["turn"] < len(dialog["messages"]):
        dialog["next"] = dialog["messages"][dialog["turn"]]
    else:
        dialog["status"] = "bitti"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--items", required=True)
    parser.add_argument("--db", nargs="+", required=True, help="ad=yol")
    parser.add_argument("--state", required=True)
    parser.add_argument("--replies")
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--examples", action="store_true", help="benzer örnek seçimi açık")
    args = parser.parse_args()

    paths = dict(pair.split("=", 1) for pair in args.db)
    items = json.loads(Path(args.items).read_text("utf-8"))
    dialogs = {}
    if Path(args.state).exists():
        dialogs = {dialog["key"]: dialog for dialog in json.loads(Path(args.state).read_text("utf-8"))}
    for item in items:
        for db in item["dbs"]:
            dialogs.setdefault(f"{item['id']}@{db}", new_dialog(item, db))
    if args.replies:
        for key, reply in json.loads(Path(args.replies).read_text("utf-8")).items():
            if dialogs[key]["status"] == "bekliyor":
                dialogs[key] |= {"status": "devam", "next": reply}

    todo = [dialog for dialog in dialogs.values() if dialog["status"] == "devam"]
    lock = threading.Lock()
    with ThreadPoolExecutor(args.workers) as pool:
        jobs = [pool.submit(advance, dialog, paths[dialog["db"]], args.examples) for dialog in todo]
        for number, job in enumerate(as_completed(jobs), start=1):
            job.result()
            if number % 50 == 0:
                print(f"{number}/{len(todo)}", flush=True)
                with lock:  # yarıda kalırsa biten konuşmalar kaybolmaz
                    save([d for d in dialogs.values() if d["status"] != "devam" or not d["steps"]], args.state)
    save(list(dialogs.values()), args.state)

    waiting = [{"key": d["key"], "id": d["id"], "history": [m["content"].partition("\n\nÇalıştırılan SQL:")[0] for m in d["history"]]}
               for d in dialogs.values() if d["status"] == "bekliyor"]
    save(waiting, f"{args.state}.bekleyen.json")
    counts = {name: sum(d["status"] == name for d in dialogs.values()) for name in ("bitti", "bekliyor", "takildi", "devam")}
    print(json.dumps(counts, ensure_ascii=False), "hatalı:", sum("error" in d for d in dialogs.values()))


if __name__ == "__main__":
    main()
