"""Presence status presets (emoji, label). Offline is automatic - nobody sets it."""

DEFAULT_STATUS_EMOJI = "🟢"
DEFAULT_STATUS_TEXT = "Online"
STATUS_PRESETS = [
    ("🟢", "Online"),
    ("🟡", "Away"),
    ("⛔", "Not available"),
]


def status_label(emoji: str, text: str = "") -> str:
    """What to show for somebody's status: the preset's name for a known emoji (so an older version's
    "Vibing" / "Chilling" still reads "Online" / "Away"), else their own text, else "Online"."""
    for e, label in STATUS_PRESETS:
        if e == emoji:
            return label
    return (text or "").strip() or DEFAULT_STATUS_TEXT
