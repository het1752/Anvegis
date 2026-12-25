"""Profile (full name / date of birth / bio / photo) rules."""

from __future__ import annotations

from typing import Any

from anvegis.config.settings import LimitSettings, get_settings
from anvegis.domain.images import clean_image_b64


def sanitize_profile(p: Any, limits: LimitSettings | None = None) -> dict:
    """Clamp and clean a profile dict. Applied to everything that comes from the network."""
    limits = limits or get_settings().limits
    if not isinstance(p, dict):
        p = {}

    def clean(value: Any, limit: int, multiline: bool = False) -> str:
        text = str(value or "")
        if multiline:
            text = "".join(ch for ch in text if ch == "\n" or ch >= " ")
        else:
            text = "".join(ch for ch in text if ch >= " ")
        return text.strip()[:limit]

    return {
        "full_name": clean(p.get("full_name"), limits.name_max),
        "dob": clean(p.get("dob"), limits.dob_max),
        "bio": clean(p.get("bio"), limits.bio_max, multiline=True),
        "avatar": clean_image_b64(p.get("avatar"), limits.avatar_max_bytes),  # profile photo (base64 JPEG/PNG)
    }
