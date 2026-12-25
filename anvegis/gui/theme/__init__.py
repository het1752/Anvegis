"""Visual theme: palettes, style sheet and live theme switching.

Widgets that paint with custom colours register via :func:`register` and get a
``retheme()`` call when the user switches theme, so it applies instantly."""

from __future__ import annotations

import weakref

from PyQt5.QtWidgets import QApplication

from .palettes import (
    DARK,
    DEFAULT_STATUS_COLOR,
    LIGHT,
    OFFLINE_COLOR,
    STATUS_COLORS,
    THEME_LABELS,
    gradient,
)
from .stylesheet import build_qss

__all__ = ["COLORS", "THEME_LABELS", "apply_theme", "grad", "register", "status_color"]

COLORS = dict(DARK)  # the ACTIVE palette (mutated in place by apply_theme)
current_theme = "dark"
_registered = weakref.WeakSet()


def register(widget):
    """Widget must implement retheme(); it is called when the theme changes."""
    _registered.add(widget)
    return widget


def status_color(emoji: str, online: bool = True) -> str:
    if not online:
        return OFFLINE_COLOR
    return STATUS_COLORS.get(emoji, DEFAULT_STATUS_COLOR)


def grad(horizontal: bool = True, three: bool = False, reverse: bool = False) -> str:
    """QSS brand gradient for the ACTIVE palette."""
    return gradient(COLORS, horizontal, three, reverse)


def apply_theme(app: QApplication, name: str):
    global current_theme
    current_theme = name if name in ("dark", "light") else "dark"
    COLORS.clear()
    COLORS.update(DARK if current_theme == "dark" else LIGHT)
    app.setStyle("Fusion")  # consistent look on Windows / macOS / Linux
    app.setStyleSheet(build_qss(COLORS))
    for w in list(_registered):
        try:
            w.retheme()
        except RuntimeError:  # underlying C++ widget already deleted
            pass
