"""Persistent encrypted links: handshake, link registry, receive loop, frame dispatch.

Part of :class:`anvegis.engine.Engine` (a mixin - it relies on state created in
``Engine.__init__``).
"""

from __future__ import annotations

import json
import logging
import socket
import threading
import time

from anvegis.domain.ids import group_history_key
from anvegis.domain.status import DEFAULT_STATUS_EMOJI
from anvegis.network.link import Link
from anvegis.network.sockets import Deadline, close_socket
from anvegis.protocol import recv_frame
from anvegis.protocol.messages import (
    MSG_CHAT_SETTING,
    MSG_DELETE,
    MSG_DELIVERED,
    MSG_EDIT,
    MSG_GROUP_INVITE,
    MSG_GROUP_TEXT,
    MSG_PIN,
    MSG_DIR_REPLY,
    MSG_DIR_REQ,
    MSG_PEERS,
    MSG_PING,
    MSG_PRESENCE,
    MSG_PROFILE,
    MSG_REACT,
    MSG_READ_RECEIPT,
    MSG_TEXT,
    MSG_TYPING,
)
from anvegis.security.crypto import (
    KeyMismatchError,
    ReplayError,
    decrypt_bytes,
    name_handshake_connector,
    name_handshake_listener,
    signed_kex_as_connector,
    signed_kex_as_listener,
    sync_rotation_chain,
)

log = logging.getLogger(__name__)

MAX_LIVE_LINKS = 3000  # most live links at once (measured fine at 2,500: about 57 KB and one thread each)


class LinkMixin:
    """Persistent encrypted links: handshake, link registry, receive loop, frame dispatch."""

    def _broadcast_links(self, msg_type: int, body: dict):
        with self.active_lock:
            links = list(self.active.values())
        for peer_link in links:
            self._safe_send(peer_link, msg_type, body)

    @staticmethod
    def _safe_send(link: Link, msg_type: int, body: dict) -> bool:
        try:
            link.send_json(msg_type, body)
            return True
        except OSError:
            return False

    def _incoming_handshake(self, conn):
        conn.settimeout(self.cfg.network.handshake_timeout)
        # TOTAL time limit for the whole handshake (settimeout alone only limits each single read, so a
        # peer sending one byte at a time could keep this thread - and a slot - busy forever)
        deadline = Deadline(conn, self.cfg.network.handshake_timeout).start()
        try:
            # the peer's name is only known after the (encrypted) name exchange, so the
            # trust policy (pinned key / rotation proof / key changed) runs right after it
            result = signed_kex_as_listener(conn, self.identity, None)
            aes = result.cipher
            their_name = name_handshake_listener(conn, aes, self.my_name)
            if not self._valid_account_name(their_name):
                raise ValueError("peer sent an invalid name")
            if result.their_identity_pub == self.identity.public_key_bytes():
                raise ValueError("that connection came from this very account")
            # the KEY says which person this is (two people may use the same name): -> contact handle
            proven = self._sync_chain(conn, result, their_name)
            handle = self._authorize_peer(their_name, result.their_identity_pub, result.continuity, proven)
            return aes, handle
        finally:
            deadline.cancel()
            self._hs_release(conn)  # the 'handshake in progress' slot is free again, success or not

    def _sync_chain(self, conn, result, account: str) -> set:
        """Rotation chain of any length: if this peer is not recognised from the (few) rotations in its handshake
        but I trust an older key of that account name, ask it - over the encrypted channel - for the rest.
        Returns the keys of mine it provably descends from.  Skipped (both ends alike) with a peer that does not
        advertise the exchange."""
        if not result.can_sync_chain:
            return set()
        wanted = self._chain_wanted(account, result.their_identity_pub, result.continuity)
        return sync_rotation_chain(conn, result.cipher, self.identity, result.their_identity_pub, wanted)

    def _register_link(self, link: Link) -> bool:
        """Install `link` as THE link to this peer. If two exist (both sides
        dialled at once) both ends keep the one dialled by the smaller (account name, key)."""

        def initiator(peer_link):
            return self._my_order_key() if peer_link.outgoing else self._order_key(peer_link.name)

        with self.active_lock:
            old = self.active.get(link.name)
            if old is None and len(self.active) >= MAX_LIVE_LINKS:
                refused = True
            else:
                refused = False
        if refused:  # every link is a thread and a socket: a flood of (valid) strangers must not exhaust them
            self._alert_once("links-full", f"Too many live connections ({MAX_LIVE_LINKS:,}): a new one was refused.", interval=300.0)
            return False
        with self.active_lock:
            old = self.active.get(link.name)
            if old and not old.dead:
                a, b = initiator(link), initiator(old)
                if a != b and not (a < b):
                    return False
            self.active[link.name] = link
        if old and old is not link:
            old.close()
        return True

    def _handle_incoming_chat(self, conn: socket.socket, ip: str):
        try:
            aes, their_name = self._incoming_handshake(conn)
            conn.settimeout(None)
        except Exception as e:  # noqa: BLE001 - any handshake failure rejects the connection
            close_socket(conn)
            self._alert_once("rejected-chat", f"Rejected an incoming chat connection: {e}")
            return
        if self.is_blocked(their_name):  # I blocked them: no link at all
            close_socket(conn)
            return
        self._mark_alive(their_name, ip)
        link = Link(their_name, conn, aes, outgoing=False)
        if not self._register_link(link):
            link.close()
            return
        self._start_link(link)

    def open_chat(self, name: str, quiet: bool = False) -> bool:
        if self._stop.is_set() or self.is_blocked(name):
            return False  # shut down (never create ghost links) / blocked
        with self.active_lock:
            peer_link = self.active.get(name)
            if peer_link and not peer_link.dead:
                return True
        with self._misc_lock:
            lock = self._connect_locks.setdefault(name, threading.Lock())
        with lock:
            with self.active_lock:
                peer_link = self.active.get(name)
                if peer_link and not peer_link.dead:
                    return True
            info = self.get_buddy(name)
            if not info:
                if not quiet:
                    self.bridge.error.emit(f"{self.display_name(name)} not found on the LAN.")
                return False
            if not info.get("ip") or not info.get("port"):
                if not quiet:
                    self.bridge.error.emit(
                        f"{self.display_name(name)} hasn't been seen on this network yet - no address to connect to."
                    )
                return False
            expected = self.expected_identity_pub(name)
            conn = None
            try:
                conn = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                conn.settimeout(self.cfg.network.chat_connect_timeout)
                conn.connect((info["ip"], info["port"]))
                conn.settimeout(self.cfg.network.handshake_timeout)
                result = signed_kex_as_connector(conn, self.identity, expected)
                aes, their_pub = result.cipher, result.their_identity_pub
                their_name = name_handshake_connector(conn, aes, self.my_name)
                if their_pub == self.identity.public_key_bytes():
                    raise ConnectionError(
                        "that address answered as YOU - two Anvegis copies are fighting over the same port"
                    )
                if their_name != self.account_of(name):
                    raise ValueError(f"connected to '{their_name}' instead of '{self.account_of(name)}'")
                proven = self._sync_chain(conn, result, their_name)
                conn.settimeout(None)
                handle = self._authorize_peer(their_name, their_pub, result.continuity, proven)
                if handle != name and proven:
                    # `name` was only a provisional contact for a key whose proof had not arrived yet: it is a
                    # rotation of `handle` (now merged).  Not an error - connect to the real contact.
                    conn.close()
                    threading.Thread(target=self.open_chat, args=(handle, True), daemon=True).start()
                    return False
                if handle != name:
                    if expected is not None and their_pub != expected and not proven:
                        raise KeyMismatchError("the device at that address presents an unproven different key", their_pub)
                    # the device at this address is somebody else with the same name; they are a contact of their
                    # own now, and will be dialled as that contact
                    raise ValueError("the device at that address is a different person who uses the same name")
            except Exception as e:  # noqa: BLE001 - classified right below
                if conn:
                    conn.close()
                shown = self.display_name(name)
                if isinstance(e, KeyMismatchError):
                    # the address of this contact now answers with another key (a different person, or an old
                    # address that was reused): refuse quietly, that person is shown as a contact of their own
                    self._alert_once(
                        f"mismatch-{name}",
                        f"The device at the address of {shown} presented a different identity key - connection refused.",
                    )
                    return False
                if not quiet:
                    self.bridge.error.emit(f"Could not connect to {shown}: {e}")
                if isinstance(e, ValueError):
                    self.bridge.security_alert.emit(f"Connection to {shown} refused: {e}")
                return False
            link = Link(handle, conn, aes, outgoing=True)
            self._mark_alive(handle, info["ip"])
            if not self._register_link(link):
                link.close()
                with self.active_lock:
                    return name in self.active
            self._start_link(link)
            return True

    def _start_link(self, link: Link):
        threading.Thread(target=self._receiver, args=(link,), daemon=True).start()
        self._recompute_presence()
        self._push_presence(only=link)
        self._safe_send(link, MSG_PROFILE, self.my_profile)
        self.bridge.chat_opened.emit(link.name)
        self.bridge.buddy_updated.emit()
        threading.Thread(target=self._on_link_up, args=(link.name,), daemon=True).start()

    def _on_link_up(self, name: str):
        self._send_hints_to(name)  # my ports + addresses of other people (spreads the network across routers)
        self.sync_groups_with(name)  # catch the peer up on members added while they were offline
        self._flush_outbox(name)
        self._push_controls(name)  # edits / deletes made while they were offline
        self._push_chat_settings(name)  # disappearing-messages timers
        self._resend_pending_files(name)  # 1:1 files queued while they were offline
        self._resend_group_files(name)  # group files they have not received yet
        # receipts owed for conversations the user is looking at right now
        if name in self.viewing:
            self.mark_read(name)
        for gid, g in self.groups.list_all().items():
            if name in g["members"] and group_history_key(gid) in self.viewing:
                self.mark_group_read(gid)

    def close_chat(self, name: str):
        with self.active_lock:
            peer_link = self.active.pop(name, None)
        if peer_link:
            peer_link.close()

    def _receiver(self, link: Link):
        name = link.name
        try:
            while True:
                blob = recv_frame(link.conn, self._max_frame)
                link.last_rx = time.time()
                msg_type, body = decrypt_bytes(link.aes, blob)
                self._on_frame(link, msg_type, body)
        except ReplayError as e:
            self.bridge.security_alert.emit(f"Replayed data from {name} was rejected and the link was closed: {e}")
        except Exception:  # noqa: BLE001 - a dying link is routine; log at debug and clean up below
            log.debug("link to %s ended", name, exc_info=True)
        finally:
            removed = False
            with self.active_lock:
                if self.active.get(name) is link:
                    del self.active[name]
                    removed = True
            link.close()
            if removed:
                with self.buddies_lock:
                    if name in self.buddies:
                        b = self.buddies[name]
                        b["last_seen"] = max(b.get("last_seen", 0), link.last_rx)
                        b["udp_seen"] = min(b.get("udp_seen", 0), time.time() - (self.cfg.network.buddy_timeout - 3))
                self._save_peers()
                self.bridge.typing.emit(name, "", False)
                self.bridge.chat_closed.emit(name)
                self._recompute_presence()
                self.bridge.buddy_updated.emit()

    def _on_frame(self, link: Link, msg_type: int, body: bytes):
        name = link.name
        if msg_type == MSG_PING:
            return
        if msg_type == MSG_TEXT:
            self._on_text(link, json.loads(body.decode("utf-8")), group=False)
        elif msg_type == MSG_GROUP_TEXT:
            self._on_text(link, json.loads(body.decode("utf-8")), group=True)
        elif msg_type == MSG_DELIVERED:
            d = json.loads(body.decode("utf-8"))
            self._on_delivered(name, str(d.get("id")), bool(d.get("v")), str(d.get("g") or ""))
        elif msg_type == MSG_READ_RECEIPT:
            d = json.loads(body.decode("utf-8"))
            self._on_read(name, d.get("ids") or [], str(d.get("g") or ""))
        elif msg_type == MSG_TYPING:
            d = json.loads(body.decode("utf-8"))
            self.bridge.typing.emit(name, str(d.get("g") or ""), bool(d.get("t")))
        elif msg_type == MSG_PRESENCE:
            d = json.loads(body.decode("utf-8"))
            with self.buddies_lock:
                e = self.buddies.get(name)
                if e is not None:
                    e["status_emoji"], e["status_text"] = self._clean_status(d.get("se") or DEFAULT_STATUS_EMOJI, d.get("st") or "")
            self.bridge.buddy_updated.emit()
        elif msg_type == MSG_PROFILE:
            self.peer_profiles[name] = self._clean_peer_profile(json.loads(body.decode("utf-8")))
            self._save_peers()
            self.bridge.profile_updated.emit(name)
        elif msg_type == MSG_GROUP_INVITE:
            self._on_group_invite(name, json.loads(body.decode("utf-8")))
        elif msg_type == MSG_EDIT:
            self._on_edit(name, json.loads(body.decode("utf-8")))
        elif msg_type == MSG_DELETE:
            self._on_delete(name, json.loads(body.decode("utf-8")))
        elif msg_type == MSG_CHAT_SETTING:
            self._on_chat_setting(name, json.loads(body.decode("utf-8")))
        elif msg_type == MSG_REACT:
            self._on_react(name, json.loads(body.decode("utf-8")))
        elif msg_type == MSG_PIN:
            self._on_pin(name, json.loads(body.decode("utf-8")))
        elif msg_type == MSG_PEERS:
            self._on_peers(name, json.loads(body.decode("utf-8")))
        elif msg_type == MSG_DIR_REQ:
            self._on_dir_req(link, json.loads(body.decode("utf-8")))
        elif msg_type == MSG_DIR_REPLY:
            self._on_dir_reply(name, json.loads(body.decode("utf-8")))
