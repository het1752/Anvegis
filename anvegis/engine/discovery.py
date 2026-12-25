"""UDP discovery: periodic announcements, listening for peers, goodbye packet.

Part of :class:`anvegis.engine.Engine` (a mixin - it relies on state created in
``Engine.__init__``).
"""

from __future__ import annotations

import hashlib
import json
import logging
import socket
import threading
import time

from anvegis.domain.status import DEFAULT_STATUS_EMOJI, DEFAULT_STATUS_TEXT
from anvegis.network.netutil import (
    get_local_ip,
    is_lan_address,
    same_subnet24,
    subnet_broadcast,
    valid_port,
)
from anvegis.protocol.messages import (
    MAX_DATAGRAM_BYTES,
    PROTOCOL_MAGIC,
)
from .handles import OUTCOME_CONFLICT

MAX_KEYLESS_PER_IP = 3  # new contacts that one address may create with announcements that carry no identity key

log = logging.getLogger(__name__)

MAX_BUDDIES = 15000  # sanity cap on people remembered from unauthenticated LAN announcements (was 2000: too small for a 10-12k network)
REPLY_PER_IP_S = 1.0  # a stranger gets at most one direct full announcement from us per this many seconds
_HEX = set("0123456789abcdef")


class DiscoveryMixin:
    """UDP discovery: periodic announcements, listening for peers, goodbye packet."""

    def _send_bye(self):
        """Tell the LAN we're leaving, so everyone shows us offline instantly."""
        try:
            sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sk.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            data = json.dumps(
                {
                    "magic": PROTOCOL_MAGIC,
                    "name": self.my_name,
                    "bye": True,
                    # the key says WHICH person with this name is leaving
                    "identity_pub": self.identity.public_key_bytes().hex(),
                }
            ).encode()
            targets = ["255.255.255.255", "127.0.0.1"]
            d = subnet_broadcast(self.local_ip)
            if d:
                targets.insert(1, d)
            for t in targets:
                try:
                    sk.sendto(data, (t, self.cfg.network.discovery_port))
                except OSError:
                    pass
            # people on other subnets never hear a broadcast: tell the ones I know are online directly
            for t in self._remote_peer_ips(online_only=True)[:500]:
                try:
                    sk.sendto(data, (t, self.cfg.network.discovery_port))
                except OSError:
                    pass
            sk.close()
        except OSError:
            pass

    def _announcement_payload(self) -> dict:
        """What this account announces on the LAN every few seconds."""
        cont_sig, cont_old_pub = self.identity.continuity_record()
        payload = {
            "magic": PROTOCOL_MAGIC,
            "name": self.my_name,
            "port": self.chat_port,
            "file_port": self.file_port if self.listening()["file"] else None,
            "status_emoji": self.my_status_emoji,
            "status_text": self.my_status_text,
            "identity_pub": self.identity.public_key_bytes().hex(),
        }
        if cont_sig:
            payload["continuity_sig"] = cont_sig.hex()
            payload["continuity_old_pub"] = cont_old_pub.hex()
        return payload

    def _broadcaster_loop(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        warned = False
        burst = 3  # right after start: announce a few times quickly so everybody sees us at once
        while not self._stop.is_set():
            self.local_ip = get_local_ip()
            if not self.listening()["chat"]:
                self._wake.wait(self.cfg.network.broadcast_interval)
                self._wake.clear()
                continue
            payload = self._announcement_payload()
            data = json.dumps(payload).encode("utf-8")
            targets = ["255.255.255.255", "127.0.0.1"]
            directed = subnet_broadcast(self.local_ip)
            if directed:
                targets.insert(1, directed)
            for t in targets:
                try:
                    s.sendto(data, (t, self.cfg.network.discovery_port))
                except OSError as e:
                    if t == "255.255.255.255" and not warned:
                        self.bridge.error.emit(f"LAN broadcast failed ({e}). Same-machine discovery still works.")
                        warned = True
            self._wake.wait(
                min(0.5, self.cfg.network.broadcast_interval) if burst > 0 else self.cfg.network.broadcast_interval
            )
            burst -= 1
            self._wake.clear()
        s.close()

    # ---- direct (unicast) packets: the way across routers ------------------------------------------------------
    @staticmethod
    def _pub_hash(pub: bytes) -> str:
        """Short fingerprint of an identity key (16 hex chars) used in the tiny heartbeat packets."""
        return hashlib.sha256(pub).digest()[:8].hex()

    def _pub_hash_cached(self, pub: bytes) -> str:
        h = self._pubh_memo.get(pub)
        if h is None:
            if len(self._pubh_memo) > 65536:
                self._pubh_memo.clear()
            h = self._pubh_memo[pub] = self._pub_hash(pub)
        return h

    HB_INDEX_REBUILD_S = 30.0  # a full rebuild of the key-hash index at most this often (misses are mostly strangers)

    def _hb_note_locked(self, handle: str) -> None:
        """A contact's key was set / changed: (re)index its heartbeat hash.  ``buddies_lock`` must be held."""
        pub = self._pub_of_locked(handle)
        if pub:
            self._hb_index[self._pub_hash_cached(pub)] = handle
            if self._hb_pubs.get(handle) != pub:
                self._hb_pubs[handle] = pub
                self._pub_epoch += 1  # a key changed: wire ids of group members may change (engine/groups.py)

    def _hb_rebuild_locked(self) -> None:
        idx = {}
        for hd in self.buddies:
            pub = self._pub_of_locked(hd)
            if pub:
                idx.setdefault(self._pub_hash_cached(pub), hd)
        self._hb_index = idx
        self._hb_built = time.monotonic()

    def _hb_lookup_locked(self, h: str):
        """The contact whose key hash is ``h`` (``None`` = a stranger).  A hash-index lookup instead of a scan over
        every contact; a stale entry is detected by re-checking the key, and a miss rebuilds the index at most
        every ``HB_INDEX_REBUILD_S`` seconds.  ``buddies_lock`` must be held."""
        for attempt in (0, 1):
            hd = self._hb_index.get(h)
            if hd is not None:
                pub = self._pub_of_locked(hd) if hd in self.buddies else None
                if pub is not None and self._pub_hash_cached(pub) == h:
                    return hd
                self._hb_index.pop(h, None)  # stale (contact removed or its key changed)
            if attempt == 0 and time.monotonic() - self._hb_built >= self.HB_INDEX_REBUILD_S:
                self._hb_rebuild_locked()
                continue
            return None
        return None

    def _udp_socket(self):
        with self._udp_out_lock:
            if self._udp_out is None:
                self._udp_out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            return self._udp_out

    def _send_udp(self, data: bytes, ip: str) -> bool:
        try:
            self._udp_socket().sendto(data, (ip, self.cfg.network.discovery_port))
            return True
        except OSError:
            return False

    def _hb_payload(self, probe: bool) -> bytes:
        """The tiny (~80 byte) packet that says 'I am here, this is my key hash and my ports'.  A probe (``p``) is
        always answered with a full announcement; a plain heartbeat only when the receiver does not know me."""
        d = {
            "magic": PROTOCOL_MAGIC,
            "hb": self._pub_hash_cached(self.identity.public_key_bytes()),
            "port": self.chat_port,
            "file_port": self.file_port if self.listening()["file"] else None,
        }
        if probe:
            d["p"] = 1
        return json.dumps(d, separators=(",", ":")).encode()

    def _send_hb(self, ip: str, probe: bool = False) -> bool:
        return self._send_udp(self._hb_payload(probe), ip)

    def _reply_announce(self, ip: str) -> bool:
        """Answer a stranger (or tell a newcomer about me) with my FULL announcement, directly to ``ip``.
        Rate-limited per address and overall, so probing this PC cannot make it spray packets."""
        if self._stop.is_set() or not self.listening()["chat"]:
            return False
        now = time.time()
        with self._reply_lock:
            if now - self._reply_last.get(ip, 0.0) < REPLY_PER_IP_S:
                return False
            sec = int(now)
            if self._reply_window[0] != sec:
                self._reply_window = [sec, 0]
            if self._reply_window[1] >= self.cfg.network.probe_reply_per_s:
                return False
            self._reply_window[1] += 1
            self._reply_last[ip] = now
            if len(self._reply_last) > 4096:
                self._reply_last = {k: t for k, t in self._reply_last.items() if now - t < 60}
        return self._send_udp(json.dumps(self._announcement_payload()).encode("utf-8"), ip)

    def _handle_heartbeat(self, info: dict, ip: str) -> None:
        """A tiny heartbeat / probe from ``ip``.  Known contact at that address: refresh it (still online, maybe a
        new port).  Unknown (or a probe): answer with my full announcement, so we get to know each other."""
        if not self.cfg.network.allow_public_ips and not is_lan_address(ip):
            return
        if not (same_subnet24(ip, self.local_ip) or self.reach_allows(ip)):
            return  # another network the user did not add: no answer, no refresh, nothing
        h = info.get("hb")
        if not (isinstance(h, str) and len(h) == 16 and set(h) <= _HEX):
            return
        if h == self._pub_hash_cached(self.identity.public_key_bytes()):
            return  # my own packet coming back
        port, file_port = info.get("port"), info.get("file_port")
        now = time.time()
        matched, was_online, handle = False, False, None
        with self._handle_lock, self.buddies_lock:
            hd = self._hb_lookup_locked(h)
            if hd is not None:
                entry = self.buddies[hd]
                if entry.get("ip") == ip:  # a different address is handled by the normal announcement path
                    matched, handle = True, hd
                    was_online = bool(entry.get("online"))
                    entry["udp_seen"] = now
                    entry["last_seen"] = now
                    entry["online"] = True
                    if valid_port(port):
                        entry["port"] = port
                    if valid_port(file_port):
                        entry["file_port"] = file_port
        if matched and not was_online:
            self.bridge.buddy_updated.emit()
            self._maybe_dial(handle)
            self._schedule_flush(handle)
            threading.Thread(target=self._resend_pending_files, args=(handle,), daemon=True).start()
        if info.get("p") or not matched:
            self._reply_announce(ip)

    def _announce_soon(self):
        """Somebody new just appeared: answer with our own announcement RIGHT NOW (not at the next
        periodic one), so the newcomer learns about us at once. Rate-limited."""
        now = time.time()
        if now - getattr(self, "_last_hello", 0.0) >= 1.0:
            self._last_hello = now
            self._wake.set()

    @staticmethod
    def _parse_continuity(info: dict):
        """The rotation proof in an announcement as ``[(old key, signature)]``, or ``None`` (an announcement
        carries only the newest rotation; longer chains travel in the handshake)."""
        sig_hex, old_hex = info.get("continuity_sig"), info.get("continuity_old_pub")
        if not (isinstance(sig_hex, str) and isinstance(old_hex, str)):
            return None
        try:
            return [(bytes.fromhex(old_hex), bytes.fromhex(sig_hex))]
        except ValueError:
            return None

    def _bye_handle_locked(self, name: str, pub):
        """The contact who said goodbye.  A goodbye without a key only counts when only one person uses that name
        (otherwise it could switch the wrong one off).  ``buddies_lock`` must be held."""
        handles = [h for h in self._account_handles_locked(name) if h in self.buddies]
        if pub is not None:
            for h in handles:
                if pub in self._pubs_of_locked(h):
                    return h
            return None
        return handles[0] if len(handles) == 1 else None

    def _handle_announcement(self, info: dict, ip: str, dial: bool = True) -> None:
        """One UDP announcement (or goodbye) from ``ip``.  The identity KEY says who it is: two people who use the
        same account name are two contacts (see engine/handles.py)."""
        name, port, file_port = info.get("name"), info.get("port"), info.get("file_port")
        new_pub = info.get("identity_pub")
        if not self.cfg.network.allow_public_ips and not is_lan_address(ip):
            return  # not from a private / LAN / VPN address: ignore
        if not self._valid_account_name(name):
            return
        pub_bytes = self._parse_pub(new_pub)
        if pub_bytes is not None and pub_bytes == self.identity.public_key_bytes():
            return  # my own announcement coming back to me
        if name == self.my_name and pub_bytes is None:
            return  # same name as mine and nothing to tell us apart: treat it as my own echo
        if info.get("bye"):
            with self._handle_lock, self.buddies_lock:
                who = self._bye_handle_locked(name, pub_bytes)
                if who is not None:
                    self.buddies[who]["udp_seen"] = 0
            self._recompute_presence()
            return
        if not valid_port(port):  # >= 1024: an announcement must not point us at 22, 445, 3389 ...
            return
        if not valid_port(file_port):
            file_port = None
        continuity = self._parse_continuity(info)
        # who is this?  The KEY decides: a different key under the same name is a different person
        peek = self._peek_handle(name, pub_bytes, continuity)
        live_link = bool(peek) and self._has_live_link(peek)  # (checked outside buddies_lock: lock order)
        with self._handle_lock, self.buddies_lock:
            handle, outcome = self._resolve_handle_locked(name, pub_bytes, continuity)
            if outcome == OUTCOME_CONFLICT or handle is None:
                conflict = True
            else:
                conflict = False
                existing = self.buddies.get(handle)
                if existing is None and len(self.buddies) >= MAX_BUDDIES:
                    # a flood of made-up names must not grow the table (and the contact cache) forever - but the
                    # user is told, once in a while, instead of people silently not showing up
                    log.warning("contact table is full (%d): an announcement from %s was ignored", MAX_BUDDIES, ip)
                    self._alert_once(
                        "buddies-full",
                        f"Your contact list reached its limit ({MAX_BUDDIES:,} people): new people announced on the "
                        "network are ignored until you remove contacts you no longer need.",
                        interval=600.0,
                    )
                    return
                if (
                    existing is None
                    and pub_bytes is None
                    and sum(1 for b in self.buddies.values() if b.get("ip") == ip and not b.get("identity_pub")) >= MAX_KEYLESS_PER_IP
                ):
                    return  # an announcement WITHOUT a key makes at most a few contacts per address (junk-name flood)
                if (
                    existing
                    and live_link
                    and handle == peek
                    and existing.get("ip")
                    and existing["ip"] != ip
                ):
                    return  # we are talking to them right now: an announcement from another address is not them
                was_online = bool(existing and existing.get("online"))
                old_view = (existing.get("status_emoji"), existing.get("status_text")) if existing else None
                entry = existing if existing is not None else self._blank_buddy()
                emoji, status_text = self._clean_status(
                    info.get("status_emoji", DEFAULT_STATUS_EMOJI), info.get("status_text", DEFAULT_STATUS_TEXT)
                )
                entry.update(
                    {
                        "ip": ip,
                        "port": port,
                        "file_port": file_port,
                        "last_seen": time.time(),
                        "udp_seen": time.time(),
                        "online": True,
                        "status_emoji": emoji,
                        "status_text": status_text,
                        "identity_pub": pub_bytes.hex() if pub_bytes is not None else None,
                    }
                )
                self.buddies[handle] = entry
                self._hb_note_locked(handle)
        if conflict:
            self._alert_once(
                f"tagclash-{name}",
                f"WARNING: a second person named '{name}' announced a key whose 8-character tag is the same as "
                "that of another contact. It is ignored - compare full fingerprints before trusting anybody.",
            )
            return
        new_view = (entry.get("status_emoji"), entry.get("status_text"))
        if not was_online:
            self.bridge.buddy_updated.emit()
            self._announce_soon()  # the newcomer should see us immediately too
            if not same_subnet24(ip, self.local_ip) and self.reach_allows(ip):
                self._reply_announce(ip)  # my broadcast cannot cross their router: tell them directly (only a network I added)
            if dial:
                self._maybe_dial(handle)  # ... and we connect without waiting for the 1 Hz tick
                self._schedule_flush(handle)
                threading.Thread(target=self._resend_pending_files, args=(handle,), daemon=True).start()
        elif new_view != old_view:
            self.bridge.buddy_updated.emit()

    def _discovery_listener_loop(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", self.cfg.network.discovery_port))
        except OSError as e:
            self.bridge.error.emit(f"Cannot listen for LAN discovery on UDP {self.cfg.network.discovery_port}: {e}.")
            return
        s.settimeout(self.cfg.network.discovery_poll_timeout)
        while not self._stop.is_set():
            try:
                data, (ip, _sp) = s.recvfrom(MAX_DATAGRAM_BYTES)
                if self._stop.is_set():
                    break
                info = json.loads(data.decode("utf-8"))
                if not isinstance(info, dict) or info.get("magic") != PROTOCOL_MAGIC:
                    continue
                if "hb" in info:
                    self._handle_heartbeat(info, ip)
                else:
                    self._handle_announcement(info, ip)
            except (OSError, ValueError, UnicodeDecodeError):
                continue
        s.close()
