"""Contact handles: telling two different people with the same account name apart.

Part of :class:`anvegis.engine.Engine` (a mixin - it relies on state created in ``Engine.__init__``).

A LAN has no server, so account names cannot be unique.  A person is therefore identified by their identity
KEY, and every contact gets a *handle* (see :mod:`anvegis.domain.handles`): the plain account name for the first
person seen with that name, ``Name#TAG`` for any other person who uses the same name.  Everything else in the
engine (buddies, links, history, groups, receipts, trust) already treats the "name" as an opaque key, so it
simply works with handles - only the places where a peer's name enters (UDP announcement, handshake) or leaves
(group member lists on the wire) have to translate.
"""

from __future__ import annotations

from functools import lru_cache

from anvegis.domain.fingerprint import identity_tag
from anvegis.domain.handles import account_of, make_handle, split_handle
from anvegis.domain.names import is_acceptable_name
from .tables import unhex
from anvegis.security.crypto import as_hops, rotation_ancestors

OUTCOME_KNOWN = "known"  # this exact key already belongs to a contact
OUTCOME_ROTATED = "rotated"  # the key is the signed successor of a contact's key
OUTCOME_NEW = "new"  # nobody with this key yet: a new contact (or a roster placeholder that is now filled in)
OUTCOME_CONFLICT = "conflict"  # the handle this key would get belongs to a different key (32-bit tag clash)


@lru_cache(maxsize=1 << 14)
def _hex_of(pub: bytes) -> str:
    """``pub.hex()`` remembered (the dial order of every contact is compared once per second)."""
    return pub.hex()


class HandleMixin:
    """Account name + identity key -> contact handle."""

    # ---- small helpers ---------------------------------------------------
    @staticmethod
    def account_of(handle: str) -> str:
        """The account name a contact announces (the handle without its ``#TAG``)."""
        return account_of(handle)

    def my_tag(self) -> str:
        return identity_tag(self.identity.public_key_bytes())

    def _valid_account_name(self, name) -> bool:
        """An account name announced on the network.  (It MAY equal my own name: that is then another person.)"""
        return is_acceptable_name(name, self.cfg.limits.name_max) and name != "System"

    def _valid_handle(self, handle) -> bool:
        """A contact handle: an acceptable account name, optionally followed by ``#`` + 8 hex digits."""
        if not isinstance(handle, str):
            return False
        acct, _tag = split_handle(handle)
        return self._valid_account_name(acct) and handle != self.my_name

    def _parse_pub(self, value):
        """Identity key from a hex string of the network (``None`` if absent or malformed)."""
        if not isinstance(value, str) or not value or len(value) > 8192:
            return None
        try:
            return bytes.fromhex(value)
        except ValueError:
            return None

    def _pub_of_locked(self, handle: str):
        """The key I expect for ``handle``: the pinned (handshake-authenticated) one, else the one it announced.
        ``buddies_lock`` must be held."""
        pinned = self.trust.pinned(handle)
        if pinned:
            return pinned
        info = self.buddies.get(handle)
        if info and info.get("identity_pub"):
            try:
                return unhex(info["identity_pub"])
            except ValueError:
                return None
        return None

    def _announced_pub_locked(self, handle: str):
        """The key this contact last ANNOUNCED on the LAN (``None`` if never).  ``buddies_lock`` must be held.

        For a contact whose key is pinned this is either the pinned key or a successor that was accepted because
        its announcement carried a valid rotation proof, so it can serve as the start of a further rotation."""
        info = self.buddies.get(handle)
        if info and info.get("identity_pub"):
            try:
                return unhex(info["identity_pub"])
            except ValueError:
                return None
        return None

    def _pubs_of_locked(self, handle: str) -> set:
        """Every key I can attribute to ``handle`` right now (pinned and announced)."""
        pinned = self.trust.pinned(handle)
        return {k for k in (pinned, self._announced_pub_locked(handle)) if k}

    def _account_handles_locked(self, account: str) -> list:
        """Every contact handle I know whose account name is ``account``.  ``buddies_lock`` must be held."""
        seen = set(self.buddies.handles_of(account))
        seen.update(self.trust.handles_of_account(account))
        return sorted(seen)

    # ---- resolution --------------------------------------------------------
    def _resolve_handle_locked(self, account: str, pub, continuity=None, proven=None):
        """``(handle, outcome)`` for the person who announces ``account`` with identity key ``pub``.

        ``buddies_lock`` must be held (and ``_handle_lock``, so that two people arriving at the same moment
        cannot be given the same handle).  Nothing is created or changed here."""
        mine = account == self.my_name
        plain = None if mine else account  # the plain name of MY OWN account is never a contact's handle
        handles = self._account_handles_locked(account)
        if pub is None:  # an announcement without a key (nothing to tell people apart by)
            return (plain, OUTCOME_NEW) if plain else (None, OUTCOME_CONFLICT)
        for h in handles:  # 1. exactly the key I pinned for this contact
            if pub == self.trust.pinned(h):
                return h, OUTCOME_KNOWN
        for h in handles:  # 2. a successor key this contact already announced with a valid proof
            if self.trust.pinned(h) and pub == self._announced_pub_locked(h):
                return h, OUTCOME_ROTATED
        hops = as_hops(continuity)
        if hops or proven:  # 3. a signed chain of rotations that leads from a key I know to this one
            ancestors = rotation_ancestors(pub, hops) | set(proven or ())  # (proven: checked by the chain exchange)
            for h in handles:
                if self._pubs_of_locked(h) & ancestors:
                    return h, OUTCOME_ROTATED
        for h in handles:  # 4. a contact that is not pinned yet and announced exactly this key
            if not self.trust.pinned(h) and pub == self._announced_pub_locked(h):
                return h, OUTCOME_KNOWN
        if plain and (plain not in handles or self._pub_of_locked(plain) is None):
            return plain, OUTCOME_NEW  # first person with this name (or a roster placeholder waiting for them)
        cand = make_handle(account, identity_tag(pub))
        if cand not in handles or self._pub_of_locked(cand) is None:
            return cand, OUTCOME_NEW
        return cand, OUTCOME_CONFLICT

    def _peek_handle(self, account: str, pub, continuity=None):
        """The handle ``resolve`` would return, without creating anything (``None`` on a conflict)."""
        with self._handle_lock:
            with self.buddies_lock:
                handle, outcome = self._resolve_handle_locked(account, pub, continuity)
        return None if outcome == OUTCOME_CONFLICT else handle

    def _chain_wanted(self, account: str, pub, continuity=None) -> list:
        """The keys to name when asking this peer for the rest of its rotation chain: the keys I have pinned for
        contacts of this account name - but only if the peer is not already recognised from what it sent."""
        with self._handle_lock:
            with self.buddies_lock:
                h, outcome = self._resolve_handle_locked(account, pub, continuity)
                if outcome == OUTCOME_ROTATED or (outcome == OUTCOME_KNOWN and self.trust.pinned(h) == pub):
                    return []  # recognised (a contact that merely ANNOUNCED this key does not count: unproven)
                pins = (self.trust.pinned(h) for h in self._account_handles_locked(account))
                return [k for k in dict.fromkeys(p for p in pins if p) if k != pub]

    # ---- what the UI shows ---------------------------------------------------
    def contact_tag(self, handle: str) -> str:
        """The 8-character tag of a contact's key ('' while their key is not known yet)."""
        tag = self.trust.tag(handle)
        if tag:
            return tag
        pub = self.expected_identity_pub(handle)
        if pub:
            return identity_tag(pub)
        return split_handle(handle)[1] or ""

    def is_ambiguous(self, handle: str) -> bool:
        """True if another person I know (or I myself) uses the same account name."""
        acct = account_of(handle)
        if acct == self.my_name:
            return True
        with self.buddies_lock:
            return len(self.buddies.handles_of(acct)) > 1

    # ---- ordering (who dials) --------------------------------------------------
    def _order_key(self, handle: str) -> tuple:
        """Sort key of a contact that BOTH ends compute identically (account name, then key)."""
        pub = self.expected_identity_pub(handle)
        return (account_of(handle), _hex_of(pub) if pub else "")

    def _my_order_key(self) -> tuple:
        return (self.my_name, _hex_of(self.identity.public_key_bytes()))

    # ---- group member ids on the wire ---------------------------------------
    def member_wire_id(self, handle: str) -> str:
        """How a group member is written in a group update: the account name, plus ``#TAG`` of their current
        key when another person I know shares that name (so the receiver can tell which one is meant)."""
        if handle == self.my_name:
            return handle
        acct = account_of(handle)
        if not self.is_ambiguous(handle):
            return acct
        pub = self.expected_identity_pub(handle)
        return make_handle(acct, identity_tag(pub)) if pub else acct

    def member_handle_from_wire(self, wire_id: str, sender: str = ""):
        """The local handle for a member id of a group update, or ``None`` if it cannot be told which person is
        meant (several people use that name and nothing in the id says which).

        * ``Name#TAG``  -> the contact of that name whose key has that tag; nobody known with it -> a roster
          placeholder ``Name#TAG`` (it is filled in when that person shows up)
        * ``Name``      -> the only contact with that name; the sender if the sender is one of several;
          nobody known -> a roster placeholder ``Name``
        Nothing is created here."""
        acct, tag = split_handle(wire_id)
        if not self._valid_account_name(acct):
            return None
        if acct == self.my_name:
            if tag is None:
                # a plain "my name": me - unless the sender is another person with my name, writing about themselves
                return sender if (sender and self.account_of(sender) == acct) else self.my_name
            if tag == self.my_tag():
                return self.my_name
        with self.buddies_lock:
            cands = self._account_handles_locked(acct)
            if tag:
                hit = [
                    h
                    for h in cands
                    if split_handle(h)[1] == tag or ((p := self._pub_of_locked(h)) and identity_tag(p) == tag)
                ]
                if len(hit) == 1:
                    return hit[0]
                return make_handle(acct, tag) if not hit else None
        if len(cands) == 1:
            return cands[0]
        if not cands:
            return None if acct == self.my_name else acct
        return sender if sender in cands else None  # several people share this name and the id does not say which
