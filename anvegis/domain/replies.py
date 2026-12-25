"""Reply quotes are shown from OUR OWN copy of the quoted message, never from what the sender claims.

A peer can put anything into the ``re`` field of a message ("Bob: I approve the transfer").  The only
thing taken from the network is the id of the message being replied to; who wrote it and what it said
is looked up in the local history.  If we do not have that message, the quote is marked as missing.
"""

from __future__ import annotations

REPLY_SNIPPET_MAX = 140  # characters of the quoted message that are kept with a reply


def resolve_reply(rid: str, entry: dict | None) -> dict:
    """The quote to store / show for the message id ``rid``; ``entry`` is the local copy (or None)."""
    if not entry:
        return {"id": rid, "sender": "", "text": "", "missing": True}
    text = entry.get("text") or ""
    if entry.get("deleted"):
        text = ""
    elif entry.get("kind") == "file":
        text = "File: " + text
    return {"id": rid, "sender": entry.get("sender", ""), "text": text[:REPLY_SNIPPET_MAX]}
