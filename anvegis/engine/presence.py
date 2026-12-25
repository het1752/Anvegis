"""Who is online: buddy table, real-time presence, keep-alive pings, auto-dial.

Part of :class:`anvegis.engine.Engine` (a mixin - it relies on state created in
``Engine.__init__``).
"""

from __future__ import annotations

import logging
import threading
import time

from anvegis.domain.names import neutralize_markup
from anvegis.network.link import Link

from .tables import unhex
from anvegis.protocol.messages import (
    MSG_PING,
    MSG_PRESENCE,
)

log = logging.getLogger(__name__)


class PresenceMixin:
    """Who is online: buddy table, real-time presence, keep-alive pings, auto-dial."""

    def set_status(self, emoji: str, text: str):
        self.my_status_emoji, self.my_status_text = emoji, text
        self._push_presence()
        self._wake.set()

    def rotate_identity_now(self) -> bool:
        """"Rotate identity key now": new key signed by the old one, then everybody is told AT ONCE.

        Links that were opened with the old key are closed, so every friend reconnects (they recognise the new key
        by its signed chain), pins it and shows the new fingerprint.  Without this the old links stayed open with
        the old key and friends kept showing the old fingerprint (or a second contact) until a restart."""
        self.identity._meta["created"] = 0
        self.identity._save()
        if not self.identity.rotate_if_due():
            return False
        with self.active_lock:
            names = list(self.active)
        for n in names:
            self.close_chat(n)
        self._last_dial.clear()  # reconnect right away, not after the retry interval
        self._wake.set()  # announce the new key now
        self._recompute_presence()
        return True

    def _push_presence(self, only: Link = None):
        body = {"se": self.my_status_emoji, "st": self.my_status_text}
        if only:
            self._safe_send(only, MSG_PRESENCE, body)
        else:
            self._broadcast_links(MSG_PRESENCE, body)

    def buddy_snapshot(self) -> dict:
        with self.buddies_lock:
            return {n: dict(i) for n, i in self.buddies.items()}

    def get_buddy(self, name: str) -> dict:
        with self.buddies_lock:
            return dict(self.buddies.get(name) or {})

    def is_online(self, name: str) -> bool:
        return bool(self.get_buddy(name).get("online"))

    def _recompute_presence(self):
        """online = live link OR heard on UDP in the last self.cfg.network.buddy_timeout seconds.
        Runs every second and on every link event, so changes show immediately."""
        now = time.time()
        with self.active_lock:
            live = {
                n
                for n, peer_link in self.active.items()
                if not peer_link.dead and now - peer_link.last_rx < self.cfg.network.link_timeout
            }
        changed = False
        with self.buddies_lock:
            for n, i in self.buddies.items():
                if n in live:
                    on = True
                    i["last_seen"] = max(i.get("last_seen", 0), now)
                else:
                    on = now - i.get("udp_seen", 0) < self.cfg.network.buddy_timeout
                if i.get("online") != on:
                    i["online"] = on
                    changed = True
        if changed:
            self.bridge.buddy_updated.emit()

    @staticmethod
    def _blank_buddy() -> dict:
        return {
            "ip": None,
            "port": None,
            "file_port": None,
            "last_seen": 0,
            "online": False,
            "status_emoji": "⚪",
            "status_text": "Offline",
            "identity_pub": None,
            "udp_seen": 0,
        }

    def expected_identity_pub(self, name: str):
        pinned = self.trust.pinned(name)  # authenticated on a past handshake: beats an unauthenticated broadcast
        if pinned:
            return pinned
        with self.buddies_lock:
            info = self.buddies.get(name)
        if info and info.get("identity_pub"):
            return unhex(info["identity_pub"])
        return None

    def remember_identity_pub(self, name: str, pub_bytes: bytes):
        with self.buddies_lock:
            if name in self.buddies:
                self.buddies[name]["identity_pub"] = pub_bytes.hex()
                self._hb_note_locked(name)

    def _valid_peer_name(self, name) -> bool:
        """A contact handle (kept under this name for the callers that used to pass a bare account name)."""
        return self._valid_handle(name)

    def _has_live_link(self, name: str) -> bool:
        with self.active_lock:
            peer_link = self.active.get(name)
            return bool(peer_link and not peer_link.dead)

    def _clean_status(self, emoji, text) -> tuple:
        """Status emoji / text from the network: plain text, length-limited, no markup."""
        lim = self.cfg.limits
        return (
            neutralize_markup(str(emoji if emoji is not None else ""))[: lim.status_emoji_max],
            neutralize_markup("".join(ch for ch in str(text if text is not None else "") if ch >= " "))[
                : lim.status_text_max
            ],
        )

    def _mark_alive(self, name: str, ip: str):
        with self.buddies_lock:
            e = self.buddies.setdefault(name, self._blank_buddy())
            e["ip"] = ip
            e["last_seen"] = time.time()

    def _maintenance_loop(self):
        """1 Hz: presence recompute, keep-alive pings, dead-link watchdog, auto-dial."""
        while not self._stop.wait(self.cfg.network.maintenance_tick):
            now = time.time()
            with self.active_lock:
                links = list(self.active.values())
            for peer_link in links:
                if peer_link.dead:
                    continue
                if now - peer_link.last_rx > self.cfg.network.link_timeout:
                    peer_link.close()  # receiver thread notices and cleans up
                elif now - peer_link.last_tx >= self.cfg.network.link_ping_interval:
                    try:
                        peer_link.send(MSG_PING, b"")
                    except OSError:
                        peer_link.close()
            self._recompute_presence()
            self._auto_dial_tick(now)

    def _auto_dial_tick(self, now: float) -> None:
        # auto-dial (the smaller (name, key) dials, so two peers never dial each other at once).  Once the
        # automatic links are at their limit nothing is dialled, so the contact table is not even walked;
        # otherwise only contacts that are on the network right now are looked at (and copied).
        cap = self.cfg.network.max_auto_links
        with self.active_lock:
            full = bool(cap) and len(self.active) >= cap
        if full:
            return
        timeout = self.cfg.network.buddy_timeout
        with self.buddies_lock:
            nearby = [
                (n, dict(i))
                for n, i in self.buddies.items()
                if now - i.get("udp_seen", 0) < timeout and i.get("port") and i.get("ip")
            ]
        for n, i in nearby:
            self._maybe_dial(n, i)

    def _maybe_dial(self, n: str, info: dict = None):
        """Open a live link to ``n`` if they are on the LAN and we are the one who should dial.

        Normally the smaller (account name, key) dials. If WE cannot accept connections (no listener), nobody can
        dial us, so we dial everybody."""
        if self._stop.is_set() or self.is_blocked(n):
            return
        now = time.time()
        i = info if info is not None else self.get_buddy(n)
        if not (now - i.get("udp_seen", 0) < self.cfg.network.buddy_timeout and i.get("port") and i.get("ip")):
            return
        cap = self.cfg.network.max_auto_links
        with self.active_lock:
            has = n in self.active
            full = bool(cap) and len(self.active) >= cap  # beyond the cap links open on demand (chat / send)
        if has or full or now - self._last_dial.get(n, 0) < self.cfg.network.autodial_retry_interval:
            return  # (the cheap checks first: the order key below is built from a 1,952-byte key)
        if self.listening()["chat"] and self._my_order_key() > self._order_key(n):
            return
        self._last_dial[n] = now
        threading.Thread(target=self.open_chat, args=(n, True), daemon=True).start()
