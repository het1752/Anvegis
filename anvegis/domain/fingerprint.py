"""Human-checkable fingerprint of a public key (read it out over the phone to compare)."""

from __future__ import annotations

import hashlib

FINGERPRINT_HEX_CHARS = 32  # 128 bits (was 64): a look-alike key would need ~2**128 work to forge
FINGERPRINT_GROUP = 4
FINGERPRINT_LINE_GROUPS = 4  # groups per line -> two lines of 16 hex characters


IDENTITY_TAG_CHARS = 8  # 32 bits (was 24): two different people with the same name are told apart by it


def identity_tag(pub: bytes) -> str:
    """A short tag (e.g. ``A3F9C1D2``) shown next to a contact's name so that two different people who use
    the same name can be told apart.  It is the start of their fingerprint, so it is only a quick visual
    cue: the pinned key itself is what protects the chat, and the full fingerprint is what you compare."""
    return hashlib.sha256(pub).hexdigest()[:IDENTITY_TAG_CHARS].upper()


def fingerprint_of(pub: bytes) -> str:
    digest = hashlib.sha256(pub).hexdigest()[:FINGERPRINT_HEX_CHARS].upper()
    groups = [digest[i : i + FINGERPRINT_GROUP] for i in range(0, FINGERPRINT_HEX_CHARS, FINGERPRINT_GROUP)]
    lines = [" ".join(groups[i : i + FINGERPRINT_LINE_GROUPS]) for i in range(0, len(groups), FINGERPRINT_LINE_GROUPS)]
    return "\n".join(lines)
