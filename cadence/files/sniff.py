"""Content checks for attachments. The type comes from the bytes, never from the extension the
browser claims, and a file name is only ever shown, never used as a path."""

from __future__ import annotations

import re

# kind (the setting's word) -> (content type, download extension)
ALLOWED_KINDS = {
    "pdf": ("application/pdf", ".pdf"),
    "png": ("image/png", ".png"),
    "jpg": ("image/jpeg", ".jpg"),
}


def sniff(data: bytes) -> str | None:
    """The kind of a file by its leading bytes: 'pdf', 'png', 'jpg', or None."""
    head = data[:1024]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if b"%PDF-" in head[:1024] and head.lstrip(b"\x00\t\n\r\x0c ").startswith(b"%PDF-"):
        return "pdf"
    return None


_BAD = re.compile(r"[^\w .()\-+,&#]", re.UNICODE)


def safe_display_name(name: str | None, kind: str = "pdf", limit: int = 120) -> str:
    """A file name that is safe to show and to offer in a download header: no path, no control
    characters, no quotes, and an extension that matches the real content."""
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    base = _BAD.sub("_", "".join(ch for ch in base if ch.isprintable())).strip(" .")
    stem, dot, ext = base.rpartition(".")
    if not dot or not stem:
        stem, ext = base, ""
    wanted = ALLOWED_KINDS.get(kind, ("", ""))[1].lstrip(".")
    if ext.lower() not in {"pdf", "png", "jpg", "jpeg"}:
        stem = base  # an unknown ending is part of the name; the real extension is added below
    stem = stem.strip(" .")[: limit - 5] or "file"
    return f"{stem}.{wanted}" if wanted else stem
