"""Image attachments for the Grok Bot bridge. Files live under <Interface data>/media/."""
from __future__ import annotations

import uuid
from pathlib import Path

from .paths import user_data

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}


def media_root() -> Path:
    p = user_data() / "media"
    p.mkdir(parents=True, exist_ok=True)
    return p


def new_media_path(ext: str = ".jpg") -> Path:
    ext = ext if ext.startswith(".") else f".{ext}"
    if ext.lower() not in IMAGE_EXTS:
        ext = ".jpg"
    return media_root() / f"{uuid.uuid4().hex}{ext.lower()}"


def is_image_path(path: str | Path) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXTS


def attachments_of(msg: dict) -> list[dict]:
    atts = msg.get("attachments")
    if isinstance(atts, list):
        out = []
        for a in atts:
            if isinstance(a, dict) and a.get("path"):
                out.append(a)
            elif isinstance(a, str):
                out.append({"path": a, "name": Path(a).name, "mime": MIME_BY_EXT.get(Path(a).suffix.lower(), "image/png")})
        return out
    return []


def save_encoded(data: bytes, mime: str, name: str) -> dict:
    ext = ".png" if mime == "image/png" else ".jpg"
    path = new_media_path(ext)
    path.write_bytes(data)
    return {
        "path": str(path),
        "name": name or path.name,
        "mime": mime,
        "bytes": len(data),
    }
