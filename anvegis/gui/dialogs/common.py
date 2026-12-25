"""Helpers shared by the dialogs."""

from __future__ import annotations

from PyQt5.QtWidgets import QLabel

from anvegis.domain.fingerprint import fingerprint_of


def hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("Hint")
    label.setWordWrap(True)
    return label


def fingerprint_from_pub_hex(pub_hex: str) -> str:
    if not pub_hex:
        return "(not yet known)"
    return fingerprint_of(bytes.fromhex(pub_hex))
