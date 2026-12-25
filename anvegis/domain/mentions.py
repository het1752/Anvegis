"""@mentions in group messages: "@Alice hello" mentions the member called Alice.

A mention is the member's EXACT name after an "@" that is not part of a longer word, so it also
works for names with spaces and never fires on e-mail addresses ("bob@alice.com")."""

from __future__ import annotations

import re
from collections.abc import Iterable


def mention_pattern(names: Iterable[str]):
    """Regex matching ``@<one of names>`` (longest names first so "Ann Lee" wins over "Ann")."""
    ordered = sorted({n for n in names if n}, key=len, reverse=True)
    if not ordered:
        return None
    alt = "|".join(re.escape(n) for n in ordered)
    return re.compile(rf"(?<![\w@])@({alt})(?![\w])")


def find_mentions(text: str, names: Iterable[str]) -> list[str]:
    """The members mentioned in ``text``, in order, without repeats."""
    pat = mention_pattern(names)
    if not pat:
        return []
    seen: list[str] = []
    for m in pat.finditer(text or ""):
        if m.group(1) not in seen:
            seen.append(m.group(1))
    return seen


def mentions_name(text: str, name: str) -> bool:
    return name in find_mentions(text, [name])
