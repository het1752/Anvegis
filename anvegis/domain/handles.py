"""Contact handles: how one *person* is told apart from another person who uses the same account name.

There is no server on a LAN, so account names can never be unique.  What IS unique is a person's identity key.
Every contact therefore has a **handle** - the string the engine, the history files, the trust store, the groups
and the GUI use as that contact's key:

* ``Alice``            the first person seen with the account name ``Alice`` (so every existing chat,
                       group and setting made before this feature keeps working unchanged)
* ``Alice#A68980AB``   a *different* person (different identity key) who also uses the name ``Alice``;
                       the 8 hex characters are the identity tag of that person's key

A handle is local to this device (it is "what I call this person").  The account name is what the peer
announces on the network.  ``#`` + 8 hex digits at the end of a name is reserved for handles: a name that
looks like one is refused on the network, so nobody can pretend to be somebody else's handle.
"""

from __future__ import annotations

import re

HANDLE_SEP = "#"
HANDLE_TAG_CHARS = 8

_HANDLE_RE = re.compile(r"^(?P<acct>.+)#(?P<tag>[0-9A-F]{8})$", re.DOTALL)


def make_handle(account: str, tag: str) -> str:
    """``Alice`` + ``A68980AB`` -> ``Alice#A68980AB``."""
    return f"{account}{HANDLE_SEP}{tag.upper()[:HANDLE_TAG_CHARS]}"


def split_handle(handle: str) -> tuple[str, str | None]:
    """``(account name, tag or None)`` of a handle (or of a plain account name)."""
    m = _HANDLE_RE.match(handle or "")
    if not m:
        return handle, None
    return m.group("acct"), m.group("tag")


def account_of(handle: str) -> str:
    """The account name behind a handle."""
    return split_handle(handle)[0]


def tag_in(handle: str) -> str | None:
    """The tag written inside a handle (``None`` for a plain one)."""
    return split_handle(handle)[1]


def looks_like_handle(name: str) -> bool:
    """True if ``name`` ends in ``#`` + 8 hex digits - that spelling is reserved for handles."""
    return bool(_HANDLE_RE.match(name or ""))
