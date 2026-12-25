"""Profiles (full name, DOB, bio), display names and the persisted peer cache.

Part of :class:`anvegis.engine.Engine` (a mixin - it relies on state created in
``Engine.__init__``).
"""

from __future__ import annotations

import logging
import os
import re
import threading

from anvegis.domain.ids import GROUP_HISTORY_PREFIX
from anvegis.domain.names import neutralize_markup
from anvegis.domain.profile import sanitize_profile
from anvegis.network.netutil import is_probe_target, valid_port
from anvegis.protocol.messages import (
    MSG_PROFILE,
)

log = logging.getLogger(__name__)

_HASHED_NAME_RE = re.compile(r"~[0-9a-f]{8}$")


class ProfileMixin:
    """Profiles (full name, DOB, bio), display names and the persisted peer cache."""

    def _clean_profile(self, profile) -> dict:
        """Clamp a profile to the configured limits (see ``ANVEGIS_*_MAX``)."""
        return sanitize_profile(profile, self.cfg.limits)

    def _clean_peer_profile(self, profile) -> dict:
        """A profile that came from the network (or the peer cache): clamped, and with no ``<`` / ``>`` that a
        label could read as HTML. (Your OWN profile is stored exactly as you typed it.)"""
        p = self._clean_profile(profile)
        for key in ("full_name", "dob", "bio"):
            p[key] = neutralize_markup(p[key])
        return p

    def _load_peers(self) -> None:
        """Restore cached profiles / last-seen times of people met before."""
        for n, d in self._peer_cache.load().items():
            if not self._valid_handle(n):
                continue
            self.peer_profiles[n] = self._clean_peer_profile(d.get("profile"))
            b = self._blank_buddy()
            b["last_seen"] = float(d.get("last_seen") or 0)
            pinned = self.trust.pinned(n)
            if pinned:
                b["identity_pub"] = pinned.hex()  # a different key announced after a restart is still caught
            # last known address: lets a restart find people on other subnets again without any scan
            ip = d.get("ip")
            if isinstance(ip, str) and is_probe_target(ip, self.cfg.network.allow_public_ips):
                b["ip"] = ip
                for key in ("port", "file_port"):
                    if valid_port(d.get(key)):
                        b[key] = d[key]
            self.buddies[n] = b

    PEERS_SAVE_DELAY_S = 2.0  # changes are collected for this long, then written in one go

    def _save_peers(self, now: bool = False) -> None:
        """Remember contacts on disk.  Normally this only marks the cache as changed and a background thread
        writes the changed rows a moment later (many link events in a row become ONE small write); ``now=True``
        writes immediately (shutdown, flush_state)."""
        if now:
            self._write_peers(force=True)
            return
        self._peers_dirty.set()
        with self._peers_lock:
            if self._peers_writer is None and not self._stop.is_set():
                self._peers_writer = threading.Thread(target=self._peers_writer_loop, daemon=True, name="peers-writer")
                self._peers_writer.start()

    def _peers_writer_loop(self) -> None:
        while not self._stop.is_set():
            if not self._peers_dirty.wait(1.0):
                continue
            if self._stop.wait(self.PEERS_SAVE_DELAY_S):
                return  # shutting down: shutdown() writes the final state itself
            self._peers_dirty.clear()
            try:
                self._write_peers()
            except Exception:  # noqa: BLE001 - the writer must not die
                log.exception("could not save the contact cache")

    def _write_peers(self, force: bool = False) -> None:
        with self.buddies_lock:
            data = {
                n: {
                    "profile": self.peer_profiles.get(n, {}),
                    "last_seen": i.get("last_seen", 0),
                    "ip": i.get("ip"),
                    "port": i.get("port"),
                    "file_port": i.get("file_port"),
                }
                for n, i in self.buddies.items()
            }
        self._peer_cache.save(data, force=force)

    def set_profile(self, profile: dict):
        self.my_profile = self._clean_profile(profile)
        self._broadcast_links(MSG_PROFILE, self.my_profile)

    def peer_profile(self, name: str) -> dict:
        return dict(self.peer_profiles.get(name) or {"full_name": "", "dob": "", "bio": "", "avatar": ""})

    def peer_tag(self, name: str) -> str:
        """The 8-character identity tag of a contact ('' while their key is not known yet)."""
        return self.contact_tag(name)

    def remove_contact(self, name: str):
        """Remove a contact from my list (e.g. an old duplicate left behind after somebody lost their key).
        Returns ``(ok, message)``.  Only for a contact that is offline, has no chat history and is in none of my
        groups - nothing of value is lost; if the person shows up on the LAN again they simply appear again."""
        with self.buddies_lock:
            known = name in self.buddies
        if not known:
            return False, "That contact is not in your list."
        if self.is_online(name) or self._has_live_link(name):
            return False, "That contact is online right now."
        if self.history.last_entry(name) is not None:
            return False, "This chat has messages. Clear the chat first (the bin icon in the chat), then remove the contact."
        if any(name in g["members"] for g in self.groups.list_all().values()):
            return False, "This person is a member of one of your groups."
        with self.buddies_lock:
            self.buddies.pop(name, None)
        self.peer_profiles.pop(name, None)
        self.trust.forget(name)
        self._save_peers()
        self.bridge.buddy_updated.emit()
        return True, ""

    def sender_label(self, name: str) -> str:
        """The label for the author of a message: contacts via :meth:`display_name`; me and "System" unchanged."""
        if name in (self.my_name, "System", ""):
            return name
        return self.display_name(name)

    def display_name(self, name: str) -> str:
        """How a contact is shown everywhere: ``Full Name (account)``, plus ``#TAG`` when it is needed.

        The full name is what the PEER wrote about themselves, so it is never shown alone (someone named
        'mallory' could call themselves 'Alice'): the real account name always follows it.  When another person
        (or I myself) uses the same account name, the 8-character tag of this person's identity key is added so
        the two can be told apart; for everybody else the list stays clean.  ``name`` is a contact handle."""
        acct = self.account_of(name)
        full = (self.peer_profiles.get(name) or {}).get("full_name") or ""
        base = acct if not full or full == acct else f"{full} ({acct})"
        if self.is_ambiguous(name):
            tag = self.contact_tag(name)
            return f"{base} #{tag}" if tag else base
        return base

    def _load_known_contacts_as_offline(self):
        try:
            filenames = os.listdir(self.history.dir)
        except OSError:
            return
        strays = {f"group{gid}" for gid in self.groups.list_all()}
        for fn in filenames:
            if fn in ("groups", "_local.key") or not fn.endswith(".dat"):
                continue
            contact = fn[:-4]
            if contact in strays or _HASHED_NAME_RE.search(contact):
                continue  # a group file, or a history file of a name that needed a "~hash" file name
            with self.buddies_lock:
                self.buddies.setdefault(contact, self._blank_buddy())
        for conv in self.history.conversations():  # chats saved in the history database (2.5.2 and later)
            if not conv.startswith(GROUP_HISTORY_PREFIX) and self._valid_handle(conv):
                with self.buddies_lock:
                    self.buddies.setdefault(conv, self._blank_buddy())
        for handle in self.trust.handles():  # people I pinned a key for (their file name may be a hashed one)
            if self._valid_handle(handle):
                with self.buddies_lock:
                    self.buddies.setdefault(handle, self._blank_buddy())
