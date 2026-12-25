"""Per-chat look: the colour of MY bubbles ("theme") and the wallpaper behind the messages.

Stored locally per chat / group in the preferences (``chat_style``): ``{"accent": key, "bg": key,
"bg_path": file}``; an empty dict means "the normal look". Each person sets their own."""

from __future__ import annotations

import hashlib
import os
from collections import OrderedDict

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QImage, QPainter, QPixmap

from anvegis.gui.safe_image import MAX_IMAGE_BYTES, has_allowed_ext, open_image_reader

# my bubbles: (label, colour, colour) - flat colours, the two values are equal
ACCENTS = OrderedDict(
    [
        ("green", ("Green", "#2f6f4e", "#2f6f4e")),  # the default look
        ("blue", ("Blue", "#2b5f8a", "#2b5f8a")),
        ("brick", ("Brick", "#9a4a2c", "#9a4a2c")),
        ("plum", ("Plum", "#6a4a7a", "#6a4a7a")),
        ("teal", ("Teal", "#2c6f73", "#2c6f73")),
        ("slate", ("Slate", "#4a5560", "#4a5560")),
    ]
)

# wallpapers: (label, (flat colour,), is_light). "" = no wallpaper (theme background)
BACKGROUNDS = OrderedDict(
    [
        ("sand", ("Sand", ("#e4dfd0",), True)),
        ("stone", ("Stone", ("#d4d4cf",), True)),
        ("mist", ("Pale blue", ("#d5e0e8",), True)),
        ("charcoal", ("Charcoal", ("#2a2b28",), False)),
        ("navy", ("Dark blue", ("#1f2a36",), False)),
        ("moss", ("Dark green", ("#22302a",), False)),
    ]
)

MAX_BG_SOURCE_BYTES = MAX_IMAGE_BYTES  # 7 MB; PNG / JPEG only (see safe_image.py)
BG_STORE_PX = 1280  # a chosen picture is stored shrunk to fit this
_cover_cache: dict = {}


def accent_colors(style: dict | None):
    """``(top, bottom)`` of my bubbles for this chat, or None for the normal theme."""
    key = (style or {}).get("accent")
    if key in ACCENTS and key != "green":
        _label, a, b = ACCENTS[key]
        return a, b
    return None


def background_path(style: dict | None) -> str:
    p = (style or {}).get("bg_path") or ""
    return p if p and os.path.exists(p) else ""


def is_light_background(style: dict | None) -> bool:
    key = (style or {}).get("bg")
    return bool(key in BACKGROUNDS and BACKGROUNDS[key][2])


def store_background(path: str) -> str:
    """Shrink a chosen picture and keep a copy in the Anvegis data folder (so the wallpaper survives the
    original being moved). Returns the stored path; raises ``ValueError`` with a message for the user."""
    from anvegis.storage.paths import get_app_base_dir

    if not has_allowed_ext(path):
        raise ValueError("Only PNG and JPEG pictures can be used.")
    try:
        if os.path.getsize(path) > MAX_BG_SOURCE_BYTES:
            raise ValueError("That picture is bigger than 7 MB.")
    except OSError as e:
        raise ValueError(f"Cannot read the file: {e}") from e
    reader = open_image_reader(path)  # real PNG / JPEG, size-checked before decoding
    if reader is None:
        raise ValueError("That is not a usable PNG / JPEG picture (or it is enormous).")
    reader.setAutoTransform(True)
    size = reader.size()
    k = min(1.0, BG_STORE_PX / max(size.width(), size.height()))
    reader.setScaledSize(size * k)
    img = reader.read()
    if img.isNull():
        raise ValueError("That is not a picture.")
    folder = os.path.join(get_app_base_dir(), "Backgrounds")
    os.makedirs(folder, exist_ok=True)
    name = hashlib.sha1(f"{path}{os.path.getmtime(path)}".encode(), usedforsecurity=False).hexdigest()[:16] + ".jpg"
    dest = os.path.join(folder, name)
    if not img.convertToFormat(QImage.Format_RGB32).save(dest, "JPEG", 85):
        raise ValueError("The picture could not be saved.")
    return dest


def _cover(path: str, w: int, h: int) -> QPixmap | None:
    key = (path, w, h)
    if key not in _cover_cache:
        if len(_cover_cache) > 12:
            _cover_cache.clear()
        # the stored copy is our own JPEG, but its path comes from the saved preferences: check it like any picture
        reader = open_image_reader(path)
        pm = QPixmap.fromImage(reader.read()) if reader is not None else QPixmap()
        _cover_cache[key] = (
            None if pm.isNull() else pm.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        )
    return _cover_cache[key]


def paint_background(p: QPainter, rect: QRectF, style: dict | None, default: QColor):
    """Paint the wallpaper of ``style`` (or the plain theme colour) into ``rect``."""
    style = style or {}
    w, h = int(rect.width()), int(rect.height())
    path = background_path(style) if style.get("bg") == "image" else ""
    if path and w > 0 and h > 0:
        pm = _cover(path, w, h)
        if pm is not None:
            p.drawPixmap(int(rect.x()), int(rect.y()), pm, (pm.width() - w) // 2, (pm.height() - h) // 2, w, h)
            p.fillRect(rect, QColor(0, 0, 0, 95))  # keep the white text readable on any picture
            return
    key = style.get("bg")
    if key in BACKGROUNDS:
        p.fillRect(rect, QColor(BACKGROUNDS[key][1][0]))  # flat colour, no gradient
        return
    p.fillRect(rect, default)
