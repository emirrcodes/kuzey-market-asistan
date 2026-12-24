"""Dosyaya ve terminale güvenli yazma."""

import json
import os
import tempfile
import unicodedata


def save(data, path: str) -> None:
    """Önce geçici dosyaya yazar, böylece yarım kalan yazma eski dosyayı bozmaz."""
    folder = os.path.dirname(os.path.abspath(path))
    file = tempfile.NamedTemporaryFile("w", encoding="utf-8", errors="replace", dir=folder, suffix=".tmp", delete=False)
    try:
        with file:
            json.dump(data, file, ensure_ascii=False, indent=2)
        os.chmod(file.name, 0o644)  # geçici dosyalar yalnızca sahibine açıktır
        os.replace(file.name, path)
    except BaseException:  # yarım kalan geçici dosya ortada bırakılmaz
        os.unlink(file.name)
        raise


def clean(text: str) -> str:
    """Terminali yöneten görünmez karakterleri atar. Veritabanındaki bir metin ekranı silemez, renk ya da başlık değiştiremez."""
    return "".join(char for char in text.replace("\t", " ") if char == "\n" or unicodedata.category(char) not in ("Cc", "Cf"))
