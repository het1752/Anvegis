"""Colour palettes: Graphite (dark) and Paper (light). Flat, muted colours - design tokens, not configuration.

One accent colour (a dark green) is used for buttons, my message bubbles and highlights. There are no
gradients anywhere; the old ``grad_*`` keys stay (all equal to the accent) so older code keeps working."""

from __future__ import annotations

THEME_LABELS = {"dark": "Graphite", "light": "Paper"}

DARK = {
    "bg": "#1b1c1a",
    "panel_bg": "#242522",
    "panel_bg_alt": "#2d2e2a",
    "row_hover": "#32332e",
    "border": "#4b4c45",
    "fg": "#e3e3dc",
    "muted_fg": "#9b9c92",
    "accent": "#357a58",
    "accent_hover": "#43926b",
    "accent_pressed": "#2c6648",
    "accent_text": "#ffffff",
    "highlight": "#d9a441",
    "statusbar_bg": "#151613",
    "bubble_me_fg": "#ffffff",
    "bubble_other": "#2d2e2a",
    "bubble_other_fg": "#e3e3dc",
    "link": "#6cb4e4",
    "online": "#4fb37e",
    "danger": "#e0564f",
    "grad_a": "#357a58",
    "grad_b": "#357a58",
    "grad_c": "#357a58",
}

LIGHT = {
    "bg": "#e6e6e1",
    "panel_bg": "#fbfbf8",
    "panel_bg_alt": "#efefe9",
    "row_hover": "#e2e2db",
    "border": "#a5a59c",
    "fg": "#1d1d1b",
    "muted_fg": "#5c5c55",
    "accent": "#2f6f4e",
    "accent_hover": "#3b8260",
    "accent_pressed": "#265c40",
    "accent_text": "#ffffff",
    "highlight": "#9a4a1c",
    "statusbar_bg": "#d9d9d2",
    "bubble_me_fg": "#ffffff",
    "bubble_other": "#ffffff",
    "bubble_other_fg": "#1d1d1b",
    "link": "#1d5f94",
    "online": "#2e8b57",
    "danger": "#b3261e",
    "grad_a": "#2f6f4e",
    "grad_b": "#2f6f4e",
    "grad_c": "#2f6f4e",
}

# the status emoji are part of the protocol (they travel in profiles); only the dot colour is a UI choice
STATUS_COLORS = {
    "\U0001f7e2": "#3fa56c",
    "\U0001f7e1": "#d9a441",
    "\u26d4": "#d0524b",
    "\U0001f319": "#7d8fb3",
    "\u26aa": "#8c8d84",
}

DEFAULT_STATUS_COLOR = "#3fa56c"

OFFLINE_COLOR = "#7a7b72"


def gradient(c: dict, horizontal: bool = True, three: bool = False, reverse: bool = False) -> str:
    """Kept for compatibility: the UI is flat now, so this is simply the solid accent colour."""
    return c["accent"]
