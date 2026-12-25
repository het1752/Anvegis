"""WhatsApp-style message states derived from per-recipient receipts.

    pending   - waiting in the outbox (peer offline / not connected yet)
    sent      - written to the peer's secure link
    delivered - peer stored it AND verified its SHA-256
    read      - peer opened the chat and saw it
    failed    - gave up (e.g. file integrity failure)

A receipt record per recipient is a dict: ``{"s": sent_ts, "d": delivered_ts,
"r": read_ts, "v": verified, "f": failure_reason}``.
"""

from __future__ import annotations

STATE_ORDER = {"failed": -1, "pending": 0, "sent": 1, "delivered": 2, "read": 3}


def peer_state(st: dict | None) -> str:
    """State of one message for one recipient."""
    if not st:
        return "pending"
    if st.get("r"):
        return "read"
    if st.get("d"):
        return "delivered"
    if st.get("f"):
        return "failed"
    if st.get("s"):
        return "sent"
    return "pending"


def message_state(entry: dict, recipients: list) -> str:
    """Overall state of one of MY messages, as the tick the sender sees.

    One recipient: that recipient's state. Several (a group):

    * ``failed``    - a member reported a failure
    * ``read``      - EVERY member has read it            (coloured double tick)
    * ``delivered`` - EVERY member has received it        (double tick)
    * ``sent``      - at least one member's link got it   (single tick)
    * ``pending``   - nobody has been sent it yet         (clock)

    So the clock only means "not sent to anyone yet" - one offline member no longer
    keeps the whole group message on the clock.
    """
    sts = entry.get("st") or {}
    if not recipients:
        return "pending"
    states = [peer_state(sts.get(r)) for r in recipients]
    if "failed" in states:
        return "failed"
    if all(x == "read" for x in states):
        return "read"
    if all(STATE_ORDER[x] >= STATE_ORDER["delivered"] for x in states):
        return "delivered"
    if any(STATE_ORDER[x] >= STATE_ORDER["sent"] for x in states):
        return "sent"
    return "pending"
