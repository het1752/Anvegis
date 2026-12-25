"""Peer identity trust: pinning, key-change warnings and the "verified" mark.

Part of :class:`anvegis.engine.Engine` (a mixin - it relies on state created in
``Engine.__init__``: ``self.trust``, ``self.bridge``, ``self.buddies``).
"""

from __future__ import annotations

import time

from anvegis.security.crypto import KeyMismatchError
from anvegis.storage.trust import STATUS_VERIFIED, fingerprint

from .handles import OUTCOME_CONFLICT, OUTCOME_ROTATED


class TrustMixin:
    """Decides whether a peer's ML-DSA-65 identity key is acceptable, and tells the GUI when it is not."""

    def _authorize_peer(self, account: str, their_pub: bytes, continuity, proven=None) -> str:
        """Called after a handshake whose signatures verified: decide WHICH contact this is and pin its key.

        The identity KEY decides who somebody is, not the name they announce: a key that already belongs to a
        contact is that contact; a signed rotation of a contact's key is that contact too; any other key under
        the same account name is a different person and gets a contact (handle) of their own.

        Returns the contact handle.  Raises ``KeyMismatchError`` (and warns the user, once) only in the
        near-impossible case that the handle this key would get belongs to another key already."""
        with self._handle_lock:
            with self.buddies_lock:
                handle, outcome = self._resolve_handle_locked(account, their_pub, continuity, proven)
                if outcome != OUTCOME_CONFLICT and handle is not None:
                    self.buddies.setdefault(handle, self._blank_buddy())
            if outcome == OUTCOME_CONFLICT or handle is None:
                if handle is not None:
                    self._on_key_mismatch(handle, their_pub)
                raise KeyMismatchError(
                    f"Another contact named '{account}' already has a key with the same 8-character tag - "
                    "refusing the connection (possible impersonation).",
                    their_pub,
                )
            if outcome == OUTCOME_ROTATED:
                self.trust.observe(handle, their_pub, rotated=True)
                self._drop_provisional(account, handle, their_pub)
                self.bridge.error.emit(f"{self.display_name(handle)}'s identity key was rotated (signed by their previous key).")
                self.bridge.buddy_updated.emit()
                self.bridge.profile_updated.emit(handle)  # an open profile card shows the new fingerprint
            else:
                self.trust.observe(handle, their_pub)
            self.remember_identity_pub(handle, their_pub)
        return handle

    def _drop_provisional(self, account: str, keep: str, pub: bytes) -> None:
        """A rotation was just recognised.  If this key had already shown up on the LAN before the proof was
        available (so it started out as a contact of its own), that unproven, empty duplicate is removed - the
        person is ``keep``.  A contact with a pinned key or with any chat history is never touched."""
        with self.buddies_lock:
            for h in self._account_handles_locked(account):
                info = self.buddies.get(h)
                if h == keep or not info or self.trust.pinned(h) or info.get("identity_pub") != pub.hex():
                    continue
                if self.history.last_entry(h) is not None or self._has_live_link(h):
                    continue
                self.buddies.pop(h, None)
                self.peer_profiles.pop(h, None)
        self.bridge.buddy_updated.emit()

    def _on_key_mismatch(self, name: str, new_pub: bytes) -> None:
        """A peer presented a different key with no proof: remember it and warn the user ONCE."""
        old = self.expected_identity_pub(name)
        if self.trust.record_change(name, new_pub):
            now = time.monotonic()
            with self._alert_lock:
                # the warning is a modal dialog: never more than one per contact per 5 minutes, and one per 3 s overall
                if now - self._kc_last.get(name, -1e9) < 300 or now - self._kc_global_last < 3:
                    return
                self._kc_last[name], self._kc_global_last = now, now
            self.bridge.key_changed.emit(name, fingerprint(old), fingerprint(new_pub))
            self._save_peers()

    # ---- API used by the GUI -------------------------------------------
    def trust_info(self, name: str) -> dict:
        info = self.trust.info(name)
        if info["status"] == "unknown":
            # not pinned yet: show the key we heard on the LAN, if any
            info["fingerprint"] = fingerprint(self.expected_identity_pub(name))
        return info

    def is_peer_verified(self, name: str) -> bool:
        return self.trust.status(name) == STATUS_VERIFIED

    def trusted_title(self, name: str) -> str:
        """Display name with a check mark once the user has verified the fingerprint."""
        return self.display_name(name) + ("  \u2714" if self.is_peer_verified(name) else "")

    def set_peer_verified(self, name: str, verified: bool) -> bool:
        ok = self.trust.set_verified(name, verified)
        if ok:
            self.bridge.buddy_updated.emit()
            self.bridge.profile_updated.emit(name)
        return ok

    def accept_new_peer_key(self, name: str) -> bool:
        """The user compared fingerprints and decided to trust the NEW key."""
        old_tag = self.trust.tag(name) or ""
        pub = self.trust.accept_pending(name)
        if pub is None:
            return False
        self.remember_identity_pub(name, pub)
        new_tag = self.trust.tag(name) or ""
        if old_tag != new_tag:
            # The history of a contact is kept per NAME, so mark the exact point where the person behind the name
            # changed: everything above this line came from the old key, everything below from the new one.
            self._system_note(
                name,
                f"\u26a0 Identity changed: you accepted a different security key for {name}. "
                f"Messages above came from key #{old_tag or '?'}; messages below come from key #{new_tag}. "
                "This may be a different person using the same name.",
            )
        self.bridge.buddy_updated.emit()
        self.bridge.profile_updated.emit(name)
        return True

    def keep_old_peer_key(self, name: str) -> None:
        self.trust.dismiss_pending(name)
        self.bridge.profile_updated.emit(name)
