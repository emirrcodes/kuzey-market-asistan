import json
import os
import tempfile


def save(data, path: str, mode: int = 0o644) -> None:
    """Önce geçici dosyaya yazar, böylece yarım kalan yazma eski dosyayı bozmaz."""
    folder = os.path.dirname(os.path.abspath(path))
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=folder, suffix=".tmp", delete=False) as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
    os.chmod(file.name, mode)  # geçici dosyalar yalnızca sahibine açıktır
    os.replace(file.name, path)
