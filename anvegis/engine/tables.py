"""Small in-memory structures that keep hot lookups O(1) (no scan over every contact).

* :class:`BuddyTable` - the contact table (``Engine.buddies``): a plain ``dict`` of ``handle -> entry`` that also
  keeps, as it is changed, an index ``account name -> handles`` and an ``epoch`` counter that grows whenever the
  SET of contacts changes.  Because the index is updated inside the dict operations themselves, no caller can
  forget to update it (all existing code keeps using the dict exactly as before).
* :func:`unhex` - ``bytes.fromhex`` for the 1,952-byte identity keys with a cache, because the same key is parsed
  again for every heartbeat / announcement otherwise.
"""

from __future__ import annotations

from functools import lru_cache

from anvegis.domain.handles import account_of

_MISSING = object()


@lru_cache(maxsize=1 << 15)
def unhex(value: str) -> bytes:
    """``bytes.fromhex`` with a cache.  Raises ``ValueError`` for malformed input (never cached)."""
    return bytes.fromhex(value)


class BuddyTable(dict):
    """``dict`` of contact handles with an account-name index and a membership epoch.

    The caller still holds ``Engine.buddies_lock`` around every use, as before; the index is only ever changed
    by the dict operations below, so it is always consistent with the keys."""

    def __init__(self, *args, **kwargs):
        super().__init__()
        self.by_account: dict = {}  # account name -> set of handles
        self.epoch = 0  # +1 each time a handle is added or removed
        if args or kwargs:
            self.update(*args, **kwargs)

    # ---- index upkeep -------------------------------------------------------
    def _added(self, key) -> None:
        self.by_account.setdefault(account_of(key), set()).add(key)
        self.epoch += 1

    def _removed(self, key) -> None:
        acct = account_of(key)
        s = self.by_account.get(acct)
        if s is not None:
            s.discard(key)
            if not s:
                del self.by_account[acct]
        self.epoch += 1

    # ---- the dict operations that add / remove keys --------------------------
    def __setitem__(self, key, value):
        new = key not in self
        super().__setitem__(key, value)
        if new:
            self._added(key)

    def __delitem__(self, key):
        super().__delitem__(key)
        self._removed(key)

    def setdefault(self, key, default=None):
        if key in self:
            return super().__getitem__(key)
        self[key] = default
        return default

    def pop(self, key, default=_MISSING):
        if key in self:
            value = super().pop(key)
            self._removed(key)
            return value
        if default is _MISSING:
            raise KeyError(key)
        return default

    def popitem(self):
        key, value = super().popitem()
        self._removed(key)
        return key, value

    def clear(self):
        super().clear()
        self.by_account.clear()
        self.epoch += 1

    def update(self, *args, **kwargs):
        for k, v in dict(*args, **kwargs).items():
            self[k] = v

    # ---- queries ---------------------------------------------------------------
    def handles_of(self, account: str):
        """Handles whose account name is ``account`` (a live set - copy it if it must outlive the lock)."""
        return self.by_account.get(account, ())
