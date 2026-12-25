"""Hash helpers shared by messaging and verification code."""

import hashlib


def sha256_hex(text: str) -> str:
    """SHA-256 of ``text`` (UTF-8) as a hex string."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
