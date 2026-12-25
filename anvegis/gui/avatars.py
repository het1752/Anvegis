"""Profile / group photos: shrink a picture to a small JPEG for sending, show it as a round avatar."""

from __future__ import annotations

import base64
import hashlib
import logging
from collections import OrderedDict

from PyQt5.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PyQt5.QtGui import QImage, QPainter, QPainterPath, QPixmap
from PyQt5.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from anvegis.gui.safe_image import MAX_IMAGE_BYTES, image_from_bytes, open_image_reader

log = logging.getLogger(__name__)

AVATAR_PX = 480  # a sent photo fits in this many pixels (keeps its shape: NOT cropped, shown round in lists)
MAX_SOURCE_BYTES = MAX_IMAGE_BYTES  # 7 MB: don't even try to decode something bigger than this (PNG / JPEG only)
_cache: OrderedDict = OrderedDict()
_CACHE_MAX = 200


class AvatarError(ValueError):
    """The picture cannot be used (message is safe to show to the user)."""


def shrink_to_fit(img: QImage, px: int = AVATAR_PX) -> QImage:
    """Scale down to fit ``px`` x ``px`` keeping the whole picture (never scaled UP, so it stays sharp)."""
    if img.width() <= px and img.height() <= px:
        return img
    return img.scaled(px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def _jpeg(img: QImage, quality: int) -> bytes:
    ba, buf = QByteArray(), QBuffer()
    buf.setBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.convertToFormat(QImage.Format_RGB32).save(buf, "JPEG", quality)
    return bytes(ba)


def avatar_b64_from_image(img: QImage, max_bytes: int) -> str:
    """A JPEG of ``img`` (whole picture, at most AVATAR_PX wide / tall) as base64, quality lowered until it fits ``max_bytes``."""
    if img.isNull():
        raise AvatarError("That is not a picture.")
    small = shrink_to_fit(img)
    for q in (88, 78, 66, 54, 42, 30):
        data = _jpeg(small, q)
        if len(data) <= max_bytes:
            return base64.b64encode(data).decode("ascii")
    raise AvatarError("The picture is too detailed to shrink small enough.")


def avatar_b64_from_file(path: str, max_bytes: int) -> str:
    """A profile / group photo from a PNG or JPEG file of at most 7 MB (anything else is refused)."""
    import os

    if not path.lower().endswith((".png", ".jpg", ".jpeg")):
        raise AvatarError("Only PNG and JPEG pictures can be used.")
    try:
        if os.path.getsize(path) > MAX_SOURCE_BYTES:
            raise AvatarError("That picture is bigger than 7 MB.")
    except OSError as e:
        raise AvatarError(f"Cannot read the file: {e}") from e
    reader = open_image_reader(path)
    if reader is None:
        raise AvatarError("That is not a usable PNG / JPEG picture (or it is enormous).")
    size = reader.size()
    reader.setAutoTransform(True)
    k = min(1.0, 2 * AVATAR_PX / max(size.width(), size.height()))  # decode a smaller copy: fast and light on memory
    reader.setScaledSize(size * k)
    return avatar_b64_from_image(reader.read(), max_bytes)


def _round(pm: QPixmap, size: int) -> QPixmap:
    out = QPixmap(size, size)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, size, size), 2, 2)
    p.setClipPath(clip)
    p.drawPixmap(0, 0, pm.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
    p.end()
    return out


def avatar_pixmap(b64: str | None, size: int, dpr: float = 2.0) -> QPixmap | None:
    """A round pixmap of the stored photo, or None when there is none / it cannot be decoded."""
    if not b64:
        return None
    key = (hashlib.sha1(b64.encode("ascii", "ignore"), usedforsecurity=False).hexdigest(), size)
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    pm = None
    try:
        img = image_from_bytes(base64.b64decode(b64), max_side=1024)  # PNG / JPEG only, size read BEFORE decoding
        if not img.isNull():
            pm = _round(QPixmap.fromImage(img), int(size * dpr))
            pm.setDevicePixelRatio(dpr)
    except Exception:  # noqa: BLE001 - a corrupt photo simply has no pixmap
        log.debug("could not decode an avatar", exc_info=True)
        pm = None
    _cache[key] = pm
    while len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)
    return pm


VIEW_PX = 480  # the big view of a photo (shown at its own size when smaller)


class AvatarViewer(QDialog):
    """A photo shown large (click a profile / group photo to open it). Esc or Close shuts it."""

    def __init__(self, b64: str, title: str, parent=None):
        super().__init__(parent)
        from anvegis.gui.icons import make_app_icon

        self.setWindowTitle(title)
        self.setWindowIcon(make_app_icon())
        lay = QVBoxLayout(self)
        pic = QLabel()
        pic.setAlignment(Qt.AlignCenter)
        img = image_from_bytes(base64.b64decode(b64), max_side=1024) if b64 else QImage()
        if not img.isNull():
            if img.width() > VIEW_PX or img.height() > VIEW_PX:
                img = img.scaled(VIEW_PX, VIEW_PX, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            pic.setPixmap(QPixmap.fromImage(img))
        lay.addWidget(pic)
        name = QLabel(title)
        name.setAlignment(Qt.AlignCenter)
        name.setStyleSheet("font-weight: bold;")
        lay.addWidget(name)
        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        row.addStretch(1)
        lay.addLayout(row)


class PhotoLabel(QLabel):
    """A round photo that opens the big view when clicked."""

    def __init__(self, b64: str, title: str):
        super().__init__()
        self._b64, self._title = b64, title
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click to see the photo")

    def mousePressEvent(self, e):
        e.accept()  # (no click-through to whatever lies behind the photo)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.pos()):
            AvatarViewer(self._b64, self._title, self.window()).exec_()
            e.accept()
            return
        super().mouseReleaseEvent(e)
