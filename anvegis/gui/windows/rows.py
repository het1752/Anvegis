"""Turns history entries into the row dicts the ChatView renders."""

from __future__ import annotations

import time

from anvegis.domain.message_state import message_state
from anvegis.domain.replies import resolve_reply


def _entry_row(
    i: int,
    e: dict,
    my_name: str,
    recipients: list,
    now: float,
    edit_window_s: float,
    can_pin: bool,
    names: list,
    by_id: dict,
    label_of=None,
) -> dict:
    mine = e["sender"] == my_name
    kind = "sys" if e["sender"] == "System" else "msg"
    deleted = bool(e.get("deleted"))
    is_file = e.get("kind") == "file" and not deleted
    in_edit_window = edit_window_s <= 0 or now - e["ts"] <= edit_window_s
    return {
        "id": e.get("id"),
        "me": my_name,
        "ts": e["ts"],
        "sender": "You" if mine else e["sender"],
        "sender_label": "You" if mine else _label(label_of, e["sender"]),
        "rx_labels": {} if deleted else {w: _label(label_of, w) for w in (e.get("rx") or {})},
        "text": e["text"],
        "filepath": None if deleted else e.get("filepath"),
        "idx": i,
        "mine": mine,
        "kind": kind,
        "state": message_state(e, recipients) if (mine and kind == "msg") else None,
        "ftype": "file" if is_file else None,
        "size": e.get("size"),
        "entry": e,
        "reply": None if deleted else _verified_quote(e.get("re"), by_id, label_of),
        "forwarded": bool(e.get("fwd")) and not deleted,
        "rx": {} if deleted else (e.get("rx") or {}),
        "pinned": bool(e.get("pin")) and not deleted,
        "starred": bool(e.get("star")) and not deleted,
        "can_pin": bool(can_pin and kind == "msg" and not deleted),
        "names": names,
        "edited": e.get("edited"),
        "deleted": deleted,
        "can_edit": bool(mine and kind == "msg" and not deleted and not is_file and in_edit_window),
    }


def _label(label_of, who):
    """Name to show for a contact handle (``label_of`` is ``Engine.sender_label``; without it the handle itself)."""
    return label_of(who) if label_of is not None and who else who


def _verified_quote(ref, by_id: dict, label_of=None):
    """Show the quoted message from OUR copy of the history, not from what the sender wrote."""
    if not isinstance(ref, dict) or not ref.get("id"):
        return None
    q = resolve_reply(ref["id"], by_id.get(ref["id"]))
    if isinstance(q, dict):
        q = {**q, "sender_label": _label(label_of, q.get("sender"))}
    return q


def _system_row(ev: dict) -> dict:
    """A line that is not stored in the history (e.g. 'X joined the group')."""
    return {
        "ts": ev["ts"],
        "sender": "System",
        "sender_label": "System",
        "rx_labels": {},
        "text": ev["text"],
        "filepath": None,
        "idx": None,
        "mine": False,
        "kind": "sys",
        "state": None,
        "ftype": None,
        "size": None,
        "entry": None,
        "id": None,
        "reply": None,
        "forwarded": False,
        "rx": {},
        "pinned": False,
        "starred": False,
        "can_pin": False,
        "names": [],
        "edited": None,
        "deleted": False,
        "can_edit": False,
    }


def build_rows(
    entries: list,
    my_name: str,
    recipients: list,
    extra_sys: list | None = None,
    edit_window_s: float = 0,
    can_pin: bool = False,
    mention_names: list | None = None,
    label_of=None,
) -> list:
    """``edit_window_s``: how long after sending my text messages stay editable (0 = no limit).
    ``can_pin``: may I pin / unpin here?  ``mention_names``: group members, to highlight @mentions."""
    now = time.time()
    names = mention_names or []
    by_id = {e["id"]: e for e in entries if e.get("id")}
    rows = [
        _entry_row(i, e, my_name, recipients, now, edit_window_s, can_pin, names, by_id, label_of)
        for i, e in enumerate(entries)
    ]
    rows.extend(_system_row(ev) for ev in extra_sys or [])
    rows.sort(key=lambda r: r["ts"])
    return rows
