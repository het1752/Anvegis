"""Small pictures (profile photo, group photo) that travel inside profile / group frames as base64."""

from __future__ import annotations

import base64
import binascii
from typing import Any

_MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")  # JPEG, PNG


def clean_image_b64(value: Any, max_bytes: int) -> str:
    """The base64 string if it is a plausible, small JPEG / PNG; "" otherwise.

    Applied to everything received from the network (the GUI still decodes it defensively)."""
    if not isinstance(value, str) or not value or len(value) > max_bytes * 4 // 3 + 8:
        return ""
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return ""
    if len(raw) > max_bytes or not raw.startswith(_MAGIC):
        return ""
    return value
