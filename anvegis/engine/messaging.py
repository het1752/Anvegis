"""Text messages: ids, SHA-256 verification, receipts, offline outbox, read marks, typing.

Part of :class:`anvegis.engine.Engine` (a mixin - it relies on state created in
``Engine.__init__``).
"""

from __future__ import annotations

import logging
import os
import threading
import time

from anvegis.domain.replies import REPLY_SNIPPET_MAX, resolve_reply
from anvegis.domain.hashing import sha256_hex
from anvegis.domain.ids import GROUP_HISTORY_PREFIX, group_history_key
from anvegis.domain.reactions import is_reaction
from anvegis.network.link import Link
from anvegis.protocol.messages import (
    MSG_CHAT_SETTING,
    MSG_DELETE,
    MSG_DELIVERED,
    MSG_EDIT,
    MSG_GROUP_TEXT,
    MSG_PIN,
    MSG_REACT,
    MSG_READ_RECEIPT,
    MSG_TEXT,
    MSG_TYPING,
)
from anvegis.storage.chat_settings import DISAPPEAR_CHOICES, ttl_label

log = logging.getLogger(__name__)

EXPIRY_CHECK_SECONDS = 30  # how often disappearing messages are swept away


class MessagingMixin:
    """Text messages: ids, SHA-256 verification, receipts, offline outbox, read marks, typing."""

    def _on_text(self, link: Link, d: dict, group: bool):
        name = link.name
        mid = str(d.get("id") or "")[: self.cfg.limits.message_id_max]
        text = str(d.get("text", ""))
        gid = str(d.get("g") or "") if group else ""
        if not mid or self.is_blocked(name):  # blocked: nothing from them is kept or shown
            return
        if len(text) > self.cfg.limits.message_max_chars:  # no honest client sends this: ignore it, do not store or show it
            self._alert_once(f"long-msg-{name}", f"{name} sent a message longer than the limit - it was ignored")
            self._safe_send(link, MSG_DELIVERED, {"id": mid, "v": False, "g": gid})  # so the sender stops retrying it
            return
        if group:
            g = self.groups.get(gid)
            if not g or name not in g["members"]:
                return  # I am not (yet) a member, or the SENDER is not one: nothing from outsiders is stored
            key = group_history_key(gid)
        else:
            key = name
        ok = sha256_hex(text) == d.get("sha256")
        is_new = ok and not self.history.has_id(key, mid)
        if is_new:
            now = time.time()
            extra = {}
            ref = self._verified_reply(key, d.get("re"))
            if ref:
                extra["re"] = ref
            if isinstance(d.get("ed"), (int, float)):
                extra["edited"] = float(d["ed"])
            if d.get("fw") is True:
                extra["fwd"] = True
            self.history.append(key, name, text, id=mid, ts=now, sts=d.get("ts"), rts=now, rs=False, v=True, **extra)
        self._safe_send(link, MSG_DELIVERED, {"id": mid, "v": ok, "g": gid})
        if is_new:
            self.bridge.typing.emit(name, gid, False)  # they sent it, so they stopped typing
            if group:
                self.bridge.group_message.emit(gid, name, text)
            else:
                self.bridge.chat_message.emit(name, text)

    def _on_delivered(self, name: str, mid: str, verified: bool, gid: str):
        key = group_history_key(gid) if gid else name
        now = time.time()

        def upd(e):
            rec = e.setdefault("st", {}).setdefault(name, {})
            rec.setdefault("s", now)
            rec["d"] = now
            rec["v"] = verified
            if not verified:
                rec["f"] = "recipient reported SHA-256 mismatch"

        if self.history.modify(key, mid, upd):
            with self._ox_lock:  # delivered (or reported as failed): no longer waiting in the outbox
                pend = (self._ox.get(name) or {}).get(key)
                if pend is not None:
                    pend.discard(mid)
                    if not pend:
                        del self._ox[name][key]
            self._receipt_changed(key)

    def _on_read(self, name: str, ids: list, gid: str):
        key = group_history_key(gid) if gid else name
        now = time.time()

        def upd(e):
            rec = e.setdefault("st", {}).setdefault(name, {})
            rec.setdefault("s", now)
            rec.setdefault("d", now)
            rec["r"] = now

        changed = False
        for mid in ids[: self.cfg.limits.receipt_max_ids]:
            changed |= self.history.modify(key, str(mid), upd)
        if changed:
            self._receipt_changed(key)

    def _clean_reply(self, r):
        """Sanitise the quoted-message reference of a reply (also used for what we receive)."""
        if not isinstance(r, dict):
            return None
        rid = str(r.get("id") or "")[: self.cfg.limits.message_id_max]
        if not rid:
            return None
        return {
            "id": rid,
            "sender": str(r.get("sender") or "")[: self.cfg.limits.name_max],
            "text": str(r.get("text") or "")[:REPLY_SNIPPET_MAX],
        }

    def _verified_reply(self, key: str, r):
        """A reply we RECEIVED: only the quoted id is taken from the sender; who wrote the quoted
        message and what it said come from our own history (a peer can claim anything)."""
        ref = self._clean_reply(r)
        if not ref:
            return None
        return resolve_reply(ref["id"], self.history.find(key, ref["id"]))

    @staticmethod
    def reply_ref(entry: dict) -> dict:
        """The reference to quote ``entry`` in a reply."""
        return resolve_reply(entry["id"], entry)

    def check_message_length(self, text: str) -> None:
        """Raise ValueError when ``text`` is longer than the message limit (65536 characters, like WhatsApp)."""
        limit = self.cfg.limits.message_max_chars
        if len(text) > limit:
            raise ValueError(f"That message is too long ({len(text):,} characters; the limit is {limit:,}).")

    def queue_text(self, name: str, text: str, reply: dict = None, forwarded: bool = False) -> dict:
        """Instant: store as 'pending' (clock). The outbox delivers it."""
        self.check_message_length(text)
        extra = {"re": ref} if (ref := self._clean_reply(reply)) else {}
        if forwarded:
            extra["fwd"] = True
        entry = self.history.append(name, self.my_name, text, st={name: {}}, **extra)
        self._ox_note(name, entry["id"], (name,))
        self.bridge.render_needed.emit(name)
        return entry

    def send_text(self, name: str, text: str, reply: dict = None, forwarded: bool = False) -> dict:
        entry = self.queue_text(name, text, reply, forwarded)
        self._flush_outbox(name)
        return entry

    def queue_group_text(self, group_id: str, text: str, reply: dict = None, forwarded: bool = False):
        info = self.groups.get(group_id)
        if not info:
            return None
        self.check_message_length(text)
        members = [m for m in info["members"] if m != self.my_name]
        extra = {"re": ref} if (ref := self._clean_reply(reply)) else {}
        if forwarded:
            extra["fwd"] = True
        entry = self.history.append(
            group_history_key(group_id), self.my_name, text, st={m: {} for m in members}, **extra
        )
        self._ox_note(group_history_key(group_id), entry["id"], members)
        self.bridge.group_render_needed.emit(group_id)
        return entry

    def send_group_text(self, group_id: str, text: str, reply: dict = None, forwarded: bool = False):
        if self.queue_group_text(group_id, text, reply, forwarded):
            self.flush_group(group_id)

    def flush_group(self, group_id: str):
        g = self.groups.get(group_id)
        for m in g["members"] if g else []:
            if m != self.my_name:
                self._schedule_flush(m)

    def flush_outbox(self, name: str):
        self._flush_outbox(name)

    def _schedule_flush(self, name: str):
        """Flush ``name``'s outbox on a pool thread (requests for the same contact that are still waiting merge)."""
        self._pool.submit(self._flush_outbox, name, key=("flush", name))

    # ---- which of my messages are still undelivered (per contact) ---------------------------------------
    # Looking for them used to scan the whole history of the contact AND of every group they are in, on every
    # flush - for every member of a group message.  Now each conversation is scanned once (the first time) and
    # afterwards only the ids that are known to be pending are looked at.
    def _undelivered(self, e: dict, name: str) -> bool:
        rec = (e.get("st") or {}).get(name)
        return (
            e.get("sender") == self.my_name
            and e.get("kind") != "file"
            and not e.get("deleted")
            and rec is not None
            and not rec.get("d")
            and not rec.get("f")
        )

    def _ox_note(self, key: str, mid: str, members) -> None:
        with self._ox_lock:
            for m in members:
                self._ox.setdefault(m, {}).setdefault(key, set()).add(mid)

    def _ox_index_key(self, key: str) -> None:
        """Scan one conversation ONCE for undelivered messages of mine (every member in it)."""
        with self._ox_lock:
            if key in self._ox_indexed:
                return
        entries = list(self.history.load(key))
        found = []
        for e in entries:
            if e.get("sender") != self.my_name or e.get("kind") == "file" or e.get("deleted"):
                continue
            for m, rec in (e.get("st") or {}).items():
                if rec is not None and not rec.get("d") and not rec.get("f"):
                    found.append((m, e["id"]))
        with self._ox_lock:
            for m, mid in found:
                self._ox.setdefault(m, {}).setdefault(key, set()).add(mid)
            self._ox_indexed.add(key)

    def _outbox_items(self, name: str):
        self._ox_index_key(name)
        with self._ox_lock:
            first = name not in self._ox_names
            self._ox_names.add(name)
        if first:  # the groups this contact is in (once per contact; later messages are noted as they are queued)
            for gid, g in self.groups.list_all().items():
                if name in g["members"]:
                    self._ox_index_key(group_history_key(gid))
        with self._ox_lock:
            wanted = {k: list(ids) for k, ids in (self._ox.get(name) or {}).items()}
        items = []
        for key, ids in wanted.items():
            gid = key[len(GROUP_HISTORY_PREFIX) :] if key.startswith(GROUP_HISTORY_PREFIX) else ""
            if gid:
                g = self.groups.get(gid)
                if not g or name not in g["members"]:
                    continue  # (kept: they may be added back)
            for mid in ids:
                e = self.history.find(key, mid)
                if e is not None and self._undelivered(e, name):
                    items.append((key, gid, e))
                else:  # delivered, failed, deleted or gone: no longer pending
                    with self._ox_lock:
                        pend = (self._ox.get(name) or {}).get(key)
                        if pend is not None:
                            pend.discard(mid)
                            if not pend:
                                del self._ox[name][key]
        items.sort(key=lambda t: t[2]["ts"])
        return items

    def _receipt_changed(self, key: str) -> None:
        """``receipt_updated`` for a conversation.  For a GROUP, a message makes every member's delivery / read
        receipt arrive within moments: those are merged into one update per 100 ms instead of one per receipt."""
        if not key.startswith(GROUP_HISTORY_PREFIX):
            self.bridge.receipt_updated.emit(key)
            return
        with self._rc_lock:
            if key in self._rc_pending:
                return
            self._rc_pending.add(key)

        def fire():
            with self._rc_lock:
                self._rc_pending.discard(key)
            self.bridge.receipt_updated.emit(key)

        timer = threading.Timer(0.1, fire)
        timer.daemon = True
        timer.start()

    def _flush_outbox(self, name: str):
        with self._misc_lock:
            lock = self._outbox_locks.setdefault(name, threading.Lock())
        with lock:
            items = self._outbox_items(name)
            if not items:
                return
            with self.active_lock:
                link = self.active.get(name)
            if not link or link.dead:
                if not self.get_buddy(name).get("online"):
                    return  # offline: stays 'pending' (clock)
                if not self.open_chat(name, quiet=True):
                    return
                with self.active_lock:
                    link = self.active.get(name)
                if not link:
                    return
            invited = set()
            for key, gid, e in items:
                if e["id"] in link.sent_ids:
                    continue
                try:
                    if gid and gid not in invited:
                        if self.groups.get(gid):
                            if not self._send_group_update(link, gid, force=False):
                                return
                        invited.add(gid)
                    payload = {"id": e["id"], "ts": e["ts"], "text": e["text"], "sha256": sha256_hex(e["text"])}
                    if gid:
                        payload["g"] = gid
                    if e.get("re"):
                        payload["re"] = e["re"]
                    if e.get("edited"):
                        payload["ed"] = e["edited"]
                    if e.get("fwd"):
                        payload["fw"] = True
                    link.send_json(MSG_GROUP_TEXT if gid else MSG_TEXT, payload)
                except OSError:
                    return
                link.sent_ids.add(e["id"])
                now = time.time()
                self.history.modify(key, e["id"], lambda x, n=name, t=now: x["st"].setdefault(n, {}).setdefault("s", t))
                self._receipt_changed(key)

    def set_viewing(self, key: str, viewing: bool):
        if viewing:
            self.viewing.add(key)
        else:
            self.viewing.discard(key)

    def _unread_ids(self, key: str, sender: str):
        return [
            e["id"]
            for e in list(self.history.load(key))
            if e.get("sender") == sender and not e.get("rs") and sender not in (self.my_name, "System")
        ]

    def _send_read_receipts(self, peer: str, key: str, gid: str):
        ids = self._unread_ids(key, peer)
        if not ids:
            return
        with self.active_lock:
            link = self.active.get(peer)
        if not link or link.dead:
            return  # sent when the link comes back
        for i in range(0, len(ids), self.cfg.limits.receipt_batch_size):
            chunk = ids[i : i + self.cfg.limits.receipt_batch_size]
            if not self._safe_send(link, MSG_READ_RECEIPT, {"ids": chunk, "g": gid, "ts": time.time()}):
                return
            for mid in chunk:
                self.history.modify(key, mid, lambda e: e.__setitem__("rs", True))

    def mark_read(self, name: str):
        self._send_read_receipts(name, name, "")

    def mark_group_read(self, group_id: str):
        key = group_history_key(group_id)
        senders = {
            e["sender"]
            for e in list(self.history.load(key))
            if not e.get("rs") and e["sender"] not in (self.my_name, "System")
        }
        for s in senders:
            self._send_read_receipts(s, key, group_id)

    def send_typing(self, name: str, typing: bool = True):
        with self.active_lock:
            link = self.active.get(name)
        if link and not link.dead:
            self._safe_send(link, MSG_TYPING, {"t": typing, "g": ""})

    def send_group_typing(self, group_id: str, typing: bool = True):
        g = self.groups.get(group_id)
        if not g:
            return
        for m in g["members"]:
            if m == self.my_name:
                continue
            with self.active_lock:
                link = self.active.get(m)
            if link and not link.dead:
                self._safe_send(link, MSG_TYPING, {"t": typing, "g": group_id})

    # ------------------------------------------------------------------
    # edit / delete for everyone
    # ------------------------------------------------------------------
    def _recipients_of(self, gid: str, key: str) -> list:
        if gid:
            g = self.groups.get(gid)
            return [m for m in g["members"] if m != self.my_name] if g else []
        return [key]

    def can_edit(self, entry: dict) -> bool:
        if not entry or entry.get("sender") != self.my_name or entry.get("deleted") or entry.get("kind") == "file":
            return False
        window = self.cfg.limits.edit_window_minutes * 60
        return window <= 0 or time.time() - entry["ts"] <= window

    def edit_message(self, key: str, mid: str, new_text: str, gid: str = "") -> bool:
        """Change the text of one of MY messages, here and on everyone's device."""
        new_text = new_text.strip()
        self.check_message_length(new_text)
        e = self.history.find(key, mid)
        if not new_text or not self.can_edit(e) or new_text == e["text"]:
            return False
        recips = self._recipients_of(gid, key)
        now = time.time()

        def upd(x):
            x["text"] = new_text
            x["edited"] = now
            ctl = x.setdefault("ctl", {})
            for r in recips:  # whoever may already hold the old text must be told
                if (x.get("st", {}).get(r) or {}).get("s") and ctl.get(r) != "del":
                    ctl[r] = "edit"

        self.history.modify(key, mid, upd)
        self.bridge.receipt_updated.emit(key)
        self._push_controls_async(recips)
        return True

    def delete_message_for_everyone(self, key: str, mid: str, gid: str = "") -> bool:
        e = self.history.find(key, mid)
        if not e or e.get("sender") != self.my_name or e.get("deleted"):
            return False
        recips = self._recipients_of(gid, key)

        def upd(x):
            x["deleted"] = True
            x["text"] = ""
            x.pop("re", None)
            x.pop("pin", None)
            x.pop("rx", None)
            x.pop("star", None)
            ctl = x.setdefault("ctl", {})
            for r in recips:
                if (x.get("st", {}).get(r) or {}).get("s"):
                    ctl[r] = "del"

        self.history.modify(key, mid, upd)
        self.bridge.receipt_updated.emit(key)
        self._push_controls_async(recips)
        return True

    def _push_controls_async(self, names):
        for n in names:
            threading.Thread(target=self._push_controls, args=(n, True), daemon=True).start()

    def _convs_with(self, name: str):
        out = [(name, "")]
        for gid, g in self.groups.list_all().items():
            if name in g["members"]:
                out.append((group_history_key(gid), gid))
        return out

    def _push_controls(self, name: str, connect: bool = False):
        """Deliver pending edits / deletes to ``name`` (right away if linked, else on link-up)."""
        with self.active_lock:
            link = self.active.get(name)
        if (
            (not link or link.dead)
            and connect
            and self.get_buddy(name).get("online")
            and self.open_chat(name, quiet=True)
        ):
            with self.active_lock:
                link = self.active.get(name)
        if not link or link.dead:
            return
        for key, gid in self._convs_with(name):
            for e in list(self.history.load(key)):
                op = (e.get("ctl") or {}).get(name)
                if op and e.get("sender") == self.my_name:
                    if op == "del":
                        ok = self._safe_send(link, MSG_DELETE, {"id": e["id"], "g": gid, "ts": time.time()})
                    else:
                        ok = self._safe_send(
                            link,
                            MSG_EDIT,
                            {
                                "id": e["id"],
                                "g": gid,
                                "text": e["text"],
                                "sha256": sha256_hex(e["text"]),
                                "ts": e.get("edited"),
                            },
                        )
                    if not ok:
                        return
                    self.history.modify(key, e["id"], lambda x, n=name: (x.get("ctl") or {}).pop(n, None))
                if (e.get("rxp") or {}).get(name):  # my reaction on this message, not delivered yet
                    emoji = (e.get("rx") or {}).get(self.my_name, "")
                    if not self._safe_send(link, MSG_REACT, {"id": e["id"], "g": gid, "emoji": emoji}):
                        return
                    self.history.modify(key, e["id"], lambda x, n=name: (x.get("rxp") or {}).pop(n, None))
                if (e.get("pinp") or {}).get(name):  # a pin / unpin of this message, not delivered yet
                    if not self._safe_send(
                        link,
                        MSG_PIN,
                        {"id": e["id"], "g": gid, "on": bool(e.get("pin")), "ts": e.get("pin") or time.time()},
                    ):
                        return
                    self.history.modify(key, e["id"], lambda x, n=name: (x.get("pinp") or {}).pop(n, None))

    def _target_entry_key(self, name: str, d: dict):
        """(history key, id) of the message a control frame from ``name`` refers to, or None."""
        mid = str(d.get("id") or "")[: self.cfg.limits.message_id_max]
        gid = str(d.get("g") or "")
        if not mid:
            return None
        if gid:
            g = self.groups.get(gid)
            if not g or name not in g["members"]:
                return None  # only current members can change messages of the group
            return group_history_key(gid), mid
        return name, mid

    def _on_edit(self, name: str, d: dict):
        tgt = self._target_entry_key(name, d)
        text = str(d.get("text", ""))
        if not tgt or not text.strip() or len(text) > self.cfg.limits.message_max_chars or sha256_hex(text) != d.get("sha256"):
            return
        key, mid = tgt
        changed = []

        def upd(e):
            # you can only ever edit YOUR OWN messages
            if e.get("sender") == name and not e.get("deleted") and e.get("kind") != "file":
                e["text"] = text
                e["edited"] = float(d["ts"]) if isinstance(d.get("ts"), (int, float)) else time.time()
                changed.append(True)

        if self.history.modify(key, mid, upd) and changed:
            self.bridge.receipt_updated.emit(key)

    def _on_delete(self, name: str, d: dict):
        tgt = self._target_entry_key(name, d)
        if not tgt:
            return
        key, mid = tgt
        changed = []

        def upd(e):
            if e.get("sender") == name and not e.get("deleted"):
                e["deleted"] = True
                e["text"] = ""
                e.pop("re", None)
                e.pop("pin", None)
                e.pop("rx", None)
                e.pop("star", None)
                e.pop("filepath", None)  # the file itself stays on disk; only the message goes
                changed.append(True)

        if self.history.modify(key, mid, upd) and changed:
            self.bridge.receipt_updated.emit(key)

    # ------------------------------------------------------------------
    # search
    # ------------------------------------------------------------------
    def search_history(self, query: str, limit: int = 200) -> list:
        """Case-insensitive search over every chat and group. Newest first."""
        q = (query or "").casefold().strip()
        if len(q) < 2:
            return []
        convs = [(n, n, "dm", self.display_name(n)) for n in list(self.buddy_snapshot())]
        convs += [(group_history_key(gid), gid, "group", g["name"]) for gid, g in self.groups.list_all().items()]
        out = []
        for key, conv, kind, label in convs:
            for e in list(self.history.load(key)):
                if e.get("sender") == "System" or e.get("deleted"):
                    continue
                text = e.get("text") or ""
                if q in text.casefold():
                    out.append(
                        {
                            "kind": kind,
                            "conv": conv,
                            "label": label,
                            "id": e["id"],
                            "sender": e["sender"],
                            "text": text,
                            "ts": e["ts"],
                        }
                    )
        out.sort(key=lambda r: r["ts"], reverse=True)
        return out[:limit]

    # ------------------------------------------------------------------
    # forward
    # ------------------------------------------------------------------
    def forward_entry(self, entry: dict, targets: list) -> list:
        """Forward one message to several chats / groups. ``targets`` = ``[("dm", name) | ("group", gid)]``.

        Text goes out marked "Forwarded"; a file is sent again (the file must still exist on this PC).
        Returns the targets that could not be served."""
        skipped = []
        is_file = entry.get("kind") == "file"
        path = entry.get("filepath")
        for kind, key in targets:
            if is_file:
                if not (path and os.path.exists(path)):
                    skipped.append((kind, key))
                elif kind == "dm":
                    threading.Thread(target=self.send_file, args=(key, path), daemon=True).start()
                elif self.groups.get(key):
                    threading.Thread(target=self.send_group_file, args=(key, path), daemon=True).start()
                else:
                    skipped.append((kind, key))
            elif kind == "dm":
                self.send_text(key, entry["text"], forwarded=True)
            elif self.groups.get(key):
                self.send_group_text(key, entry["text"], forwarded=True)
            else:
                skipped.append((kind, key))
        return skipped

    # ------------------------------------------------------------------
    # reactions
    # ------------------------------------------------------------------
    def react(self, key: str, mid: str, emoji: str, gid: str = "") -> bool:
        """Put (or, with ``emoji == ""``, remove) MY reaction on a message."""
        if emoji and not is_reaction(emoji):
            return False
        e = self.history.find(key, mid)
        if not e or e.get("deleted"):
            return False
        recips = self._recipients_of(gid, key)

        def upd(x):
            rx = x.setdefault("rx", {})
            if emoji:
                rx[self.my_name] = emoji
            else:
                rx.pop(self.my_name, None)
            if not rx:
                x.pop("rx", None)
            pend = x.setdefault("rxp", {})
            for r in recips:
                pend[r] = True

        self.history.modify(key, mid, upd)
        self.bridge.receipt_updated.emit(key)
        self._push_controls_async(recips)
        return True

    def _on_react(self, name: str, d: dict):
        tgt = self._target_entry_key(name, d)
        emoji = str(d.get("emoji", ""))
        if not tgt or (emoji and not is_reaction(emoji)):
            return
        key, mid = tgt
        info = {}

        def upd(e):
            if e.get("deleted"):
                return
            rx = e.setdefault("rx", {})
            before = rx.get(name)
            if emoji:
                rx[name] = emoji  # the sender of the frame - nobody can react in somebody else's name
            else:
                rx.pop(name, None)
            if not rx:
                e.pop("rx", None)
            if emoji and emoji != before and e.get("sender") == self.my_name:  # somebody reacted to MY message
                text = e.get("text") or ""
                info["text"] = ("File: " + text) if e.get("kind") == "file" else text

        if self.history.modify(key, mid, upd):
            self.bridge.receipt_updated.emit(key)
            if "text" in info:
                self.bridge.reaction_received.emit(key, name, emoji, info["text"][:60])

    # ------------------------------------------------------------------
    # pinned message (one per chat)
    # ------------------------------------------------------------------
    def can_pin(self, gid: str = "") -> bool:
        return self.groups.is_admin(gid, self.my_name) if gid else True

    def pinned_entry(self, key: str):
        pinned = [e for e in self.history.load(key) if e.get("pin") and not e.get("deleted")]
        return max(pinned, key=lambda e: e["pin"]) if pinned else None

    def set_pin(self, key: str, mid: str, on: bool, gid: str = "") -> bool:
        """Pin ``mid`` (the previously pinned message is unpinned) or unpin it. In a group only admins pin."""
        if not self.can_pin(gid):
            return False
        e = self.history.find(key, mid)
        if not e or e.get("deleted"):
            return False
        recips = self._recipients_of(gid, key)
        now = time.time()

        def mark(x, value):
            if value:
                x["pin"] = value
            else:
                x.pop("pin", None)
            pend = x.setdefault("pinp", {})
            for r in recips:
                pend[r] = True

        if on:
            for other in self.history.load(key):
                if other.get("pin") and other["id"] != mid:
                    self.history.modify(key, other["id"], lambda x: mark(x, 0))
        self.history.modify(key, mid, lambda x: mark(x, now if on else 0))
        self.bridge.receipt_updated.emit(key)
        self._push_controls_async(recips)
        return True

    def _on_pin(self, name: str, d: dict):
        tgt = self._target_entry_key(name, d)
        if not tgt:
            return
        key, mid = tgt
        gid = str(d.get("g") or "")
        if gid and not self.groups.is_admin(gid, name):
            return  # only admins pin in a group
        on = bool(d.get("on"))
        ts = float(d["ts"]) if isinstance(d.get("ts"), (int, float)) else time.time()
        if on:
            for other in self.history.load(key):
                if other.get("pin") and other["id"] != mid:
                    self.history.modify(key, other["id"], lambda x: x.pop("pin", None))

        def upd(e):
            if on and not e.get("deleted"):
                e["pin"] = ts
            elif not on:
                e.pop("pin", None)

        if self.history.modify(key, mid, upd):
            self.bridge.receipt_updated.emit(key)

    # ------------------------------------------------------------------
    # block
    # ------------------------------------------------------------------
    def is_blocked(self, name: str) -> bool:
        return name in self.blocked

    def set_blocked(self, name: str, blocked: bool):
        """Block / unblock a person. Blocked: their link is closed and never reopened, nothing they send
        (messages, group messages, files) is accepted. Unblocking lets the normal auto-connect resume."""
        if blocked:
            self.blocked.add(name)
            self.close_chat(name)
        else:
            self.blocked.discard(name)
            self._last_dial.pop(name, None)
        self.bridge.buddy_updated.emit()

    # ------------------------------------------------------------------
    # star ("keep"): local only, and starred messages never disappear
    # ------------------------------------------------------------------
    def set_star(self, key: str, mid: str, on: bool) -> bool:
        def upd(e):
            if on:
                e["star"] = time.time()
            else:
                e.pop("star", None)

        ok = self.history.modify(key, mid, upd)
        if ok:
            self.bridge.receipt_updated.emit(key)
        return ok

    def starred_messages(self, limit: int = 500) -> list:
        """Every starred message of every chat and group, newest star first."""
        convs = [(n, n, "dm", self.display_name(n)) for n in list(self.buddy_snapshot())]
        convs += [(group_history_key(gid), gid, "group", g["name"]) for gid, g in self.groups.list_all().items()]
        out = []
        for key, conv, kind, label in convs:
            for e in list(self.history.load(key)):
                if e.get("star") and not e.get("deleted"):
                    out.append(
                        {
                            "kind": kind,
                            "conv": conv,
                            "label": label,
                            "id": e["id"],
                            "sender": e["sender"],
                            "text": e["text"],
                            "ts": e["ts"],
                            "star": e["star"],
                            "file": e.get("kind") == "file",
                        }
                    )
        out.sort(key=lambda r: r["star"], reverse=True)
        return out[:limit]

    # ------------------------------------------------------------------
    # disappearing messages
    # ------------------------------------------------------------------
    def set_disappearing(self, key: str, ttl: int, gid: str = ""):
        """Turn the chat's disappearing-messages timer on / off for everybody in it. In a group only admins
        may. Returns ``(ok, message)``."""
        if ttl not in DISAPPEAR_CHOICES:
            return False, "That timer is not available."
        if gid and not self.groups.is_admin(gid, self.my_name):
            return False, "Only group admins can change disappearing messages."
        if self.chat_settings.set(key, ttl):
            self._system_note(key, f"You {self._ttl_sentence(ttl)}")
            self.bridge.receipt_updated.emit(key)
            self._push_chat_settings_async(self._recipients_of(gid, key))
        return True, ""

    @staticmethod
    def _ttl_sentence(ttl: int) -> str:
        if ttl <= 0:
            return "turned off disappearing messages."
        return f"turned on disappearing messages: new messages disappear after {ttl_label(ttl)}."

    def _system_note(self, key: str, text: str):
        self.history.append(key, "System", text)

    def _push_chat_settings_async(self, names):
        for n in names:
            threading.Thread(target=self._push_chat_settings, args=(n, True), daemon=True).start()

    def _push_chat_settings(self, name: str, connect: bool = False):
        with self.active_lock:
            link = self.active.get(name)
        if (
            (not link or link.dead)
            and connect
            and self.get_buddy(name).get("online")
            and self.open_chat(name, quiet=True)
        ):
            with self.active_lock:
                link = self.active.get(name)
        if not link or link.dead:
            return
        for key, gid in self._convs_with(name):
            st = self.chat_settings.get(key)
            if st["ts"] > 0:
                self._safe_send(link, MSG_CHAT_SETTING, {"g": gid, "ttl": st["ttl"], "ts": st["ts"]})

    def _on_chat_setting(self, name: str, d: dict):
        gid = str(d.get("g") or "")
        try:
            ttl, ts = int(d.get("ttl")), float(d.get("ts"))
        except (TypeError, ValueError):
            return
        if ttl not in DISAPPEAR_CHOICES or not (0 < ts < time.time() + 86400):
            return
        if gid:
            g = self.groups.get(gid)
            if not g or name not in g["members"] or not self.groups.is_admin(gid, name):
                return  # only an admin of the group sets the timer of a group
            key = group_history_key(gid)
        else:
            key = name
        if self.chat_settings.merge(key, ttl, ts):
            who = self.display_name(name)
            self._system_note(key, f"{who} {self._ttl_sentence(ttl)}")
            self.bridge.receipt_updated.emit(key)

    def _expiry_loop(self):
        while not self._stop.wait(EXPIRY_CHECK_SECONDS):
            try:
                self._expire_messages()
            except Exception:
                log.exception("expiring messages failed")

    def _expire_messages(self) -> int:
        """Delete every message whose time is up (starred ones are kept). Returns how many."""
        now = time.time()
        keys = list(self.buddy_snapshot()) + [group_history_key(g) for g in self.groups.list_all()]
        total = 0
        for key in keys:
            entries = self.history.load(key)
            gone = {i for i, e in enumerate(entries) if e.get("exp") and e["exp"] <= now and not e.get("star")}
            if gone:
                self.history.delete_at(key, gone)
                total += len(gone)
                self.bridge.receipt_updated.emit(key)
        return total
