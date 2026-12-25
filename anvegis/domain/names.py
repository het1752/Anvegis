"""Rules for names that come from the network (account names, group member names) and for
neutralising markup in text fields that are shown in labels.

A name is the identity of a person in Anvegis, so two names that LOOK the same are dangerous
(``"Alice"`` / ``"Alice "`` / ``"Ali\\u200bce"``). Invisible, control and direction-changing
characters are therefore refused, and so are ``<`` and ``>`` (they could be read as HTML by a label).
"""

from __future__ import annotations

import unicodedata

from .handles import looks_like_handle

# Cc control, Cf format (zero-width + bidi overrides such as U+202E), Cs surrogate, Co private use,
# Zl / Zp line and paragraph separators.
_BAD_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Zl", "Zp"})
_BAD_CHARS = frozenset("<>")


def is_acceptable_name(name, max_len: int | None = None) -> bool:
    """True if ``name`` may be used as a person's name on the network."""
    if not isinstance(name, str) or not name:
        return False
    if max_len is not None and len(name) > max_len:
        return False
    if name != name.strip():
        return False  # leading / trailing blanks make two names look identical
    if looks_like_handle(name):
        return False  # "Alice#A68980AB" is how Anvegis writes a contact handle - nobody may use that as a name
    for ch in name:
        if ch in _BAD_CHARS:
            return False
        cat = unicodedata.category(ch)
        if cat in _BAD_CATEGORIES:
            return False
        if cat == "Zs" and ch != " ":
            return False  # non-breaking and other exotic spaces
    return True


def name_problem(name: str, max_len: int | None = None) -> str:
    """\"\" if the name is fine, else a sentence for the user."""
    if not isinstance(name, str) or not name.strip():
        return "Please enter a name."
    if is_acceptable_name(name, max_len):
        return ""
    return (
        "That name contains characters Anvegis does not allow (invisible or control characters, "
        "unusual spaces, '<' or '>'), it starts / ends with a space, or it ends in '#' and 8 hex digits."
    )


_FULLWIDTH = {ord("<"): "\uff1c", ord(">"): "\uff1e"}


def neutralize_markup(text) -> str:
    """Make ``<`` / ``>`` in text from the network look the same but be inert (fullwidth forms), so a
    QLabel in 'auto' mode can never interpret it as HTML."""
    return str(text if text is not None else "").translate(_FULLWIDTH)
