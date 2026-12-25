"""Safe loading of pictures that come from outside (received files, profile / group photos).

Only PNG and JPEG are accepted, at most ``MAX_IMAGE_BYTES`` big and ``MAX_IMAGE_PIXELS`` large. The format
is decided from the file's first bytes (never from its name) and the decoder is forced to that format, so
Qt never falls back to its other image plugins (GIF, BMP, WebP, TIFF ...) for data a stranger sent.
"""

from __future__ import annotations

import os

from PyQt5.QtCore import QBuffer, QByteArray, QIODevice
from PyQt5.QtGui import QImage, QImageReader

ALLOWED_EXTS = (".png", ".jpg", ".jpeg")
MAX_IMAGE_BYTES = 7 * 1024 * 1024  # 7 MB
MAX_IMAGE_PIXELS = 64_000_000  # width * height
MAX_IMAGE_SIDE = 20000

PICTURE_FILTER = "Pictures (*.png *.jpg *.jpeg)"


def has_allowed_ext(path: str | None) -> bool:
    return bool(path) and path.lower().endswith(ALLOWED_EXTS)


def sniff_format(head: bytes) -> bytes | None:
    """b"png" / b"jpeg" from the first bytes of a file, or None for anything else."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return b"png"
    if head.startswith(b"\xff\xd8\xff"):
        return b"jpeg"
    return None


def size_ok(width: int, height: int) -> bool:
    return 0 < width <= MAX_IMAGE_SIDE and 0 < height <= MAX_IMAGE_SIDE and width * height <= MAX_IMAGE_PIXELS


def open_image_reader(path: str) -> QImageReader | None:
    """A reader for a PNG / JPEG file that passed every check (extension, size, real format, pixel count), else None."""
    if not has_allowed_ext(path):
        return None
    try:
        if os.path.getsize(path) > MAX_IMAGE_BYTES:
            return None
        with open(path, "rb") as f:
            fmt = sniff_format(f.read(16))
    except OSError:
        return None
    if fmt is None:
        return None
    reader = QImageReader(path, fmt)  # the format is forced: no other decoder is ever tried
    size = reader.size()
    if not size.isValid() or not size_ok(size.width(), size.height()):
        return None
    return reader


def image_from_bytes(data: bytes, max_side: int | None = None) -> QImage:
    """Decode PNG / JPEG bytes (a photo received over the network). A null QImage if it is not acceptable."""
    if not data or len(data) > MAX_IMAGE_BYTES:
        return QImage()
    fmt = sniff_format(data[:16])
    if fmt is None:
        return QImage()
    ba = QByteArray(data)
    buf = QBuffer(ba)
    buf.open(QIODevice.ReadOnly)
    reader = QImageReader(buf, fmt)
    size = reader.size()  # read from the header: nothing has been decoded yet
    if not size.isValid() or not size_ok(size.width(), size.height()):
        return QImage()
    if max_side is not None and (size.width() > max_side or size.height() > max_side):
        return QImage()
    return reader.read()
