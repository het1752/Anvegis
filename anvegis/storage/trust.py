"""Persistent trust store: which ML-DSA-65 identity key belongs to which contact.

There is no server or certificate authority in a LAN app, so trust works like SSH:

  * first successful, signature-verified handshake with a name  -> the key is PINNED
    (trust on first use, status "unverified")
  * the user compares the fingerprint out-of-band (phone / in person) and
    marks the contact VERIFIED
  * the entries are keyed by CONTACT HANDLE (see ``anvegis/domain/handles.py``), not by the bare name: a different
    person who uses the same account name gets a handle of their own (``Name#TAG``) and a separate entry
  * a contact (handle) presenting a DIFFERENT key at an address that belongs to it is refused, remembered as a
    PENDING CHANGE and shown to the user as a warning; it is only accepted if
    the user explicitly chooses "Trust new key" (which also clears "verified")
  * a different key that is signed by the pinned key (normal key rotation,
    see ``security/identity.py``) is accepted automatically and keeps its
    verified mark.

Storage: ``<data dir>/Trust/<account>/trust.db`` (SQLite, one row per contact).  A change is committed to disk
BEFORE the call returns (``synchronous=FULL``), so a pinned key, a "verified" mark or an accepted key change can
never be lost in a crash, and a change costs one small row, not a rewrite of every contact (the old ``trust.json``
was 9 MB at 2,300 contacts and was rewritten on every new contact).  An existing ``trust.json`` is imported once,
then renamed to ``trust.json.migrated``.  All entries are also held in memory, so lookups are dictionary reads.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time

from anvegis.domain.fingerprint import IDENTITY_TAG_CHARS, fingerprint_of, identity_tag
from anvegis.domain.handles import account_of

from .paths import get_trust_path
from .sqlite_util import open_db, set_aside

log = logging.getLogger(__name__)

STATUS_UNKNOWN = "unknown"  # never completed a handshake with this name
STATUS_UNVERIFIED = "unverified"  # key pinned on first use, fingerprint not compared yet
STATUS_VERIFIED = "verified"  # user compared the fingerprint
STATUS_CHANGED = "changed"  # a different, unproven key was presented: WARNING

_SCHEMA = """
CREATE TABLE IF NOT EXISTS trust(
  handle TEXT PRIMARY KEY,
  pub BLOB,
  first_seen REAL,
  verified INTEGER NOT NULL DEFAULT 0,
  verified_at REAL,
  tag TEXT,
  rotated_at REAL,
  pend_pub BLOB,
  pend_seen REAL
);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""
_UPSERT = (
    "INSERT OR REPLACE INTO trust(handle,pub,first_seen,verified,verified_at,tag,rotated_at,pend_pub,pend_seen) "
    "VALUES(?,?,?,?,?,?,?,?,?)"
)


def fingerprint(pub: bytes | None) -> str:
    """Same format as the fingerprint in Settings / the profile card."""
    if not pub:
        return "(not yet known)"
    return fingerprint_of(pub)


def _blob(value) -> bytes | None:
    """A key from the old JSON file (hex text), or ``None``."""
    if isinstance(value, str) and value:
        try:
            return bytes.fromhex(value)
        except ValueError:
            return None
    return None


class TrustStore:
    def __init__(self, my_name: str, path: str | None = None):
        self.path = path or get_trust_path(my_name)  # the OLD trust.json (kept for the one-time import)
        self.db_path = os.path.join(os.path.dirname(self.path), "trust.db")
        self._lock = threading.Lock()
        self._d: dict = {}  # handle -> entry (pub / pending["pub"] are bytes)
        self._by_acct: dict = {}  # account name -> set of handles
        self.rev = 0  # +1 on every change (caches built from trust data use it)
        self._closed = False
        self.load_problem = ""  # set when the database had to be set aside (the engine tells the user)
        self._db = self._open()
        self._load()
        migrated = self._import_old_json()
        changed = self._upgrade_tags()
        if migrated or changed:
            self._persist_all()

    # ---- persistence ---------------------------------------------------
    def _open(self) -> sqlite3.Connection:
        try:
            return open_db(self.db_path, _SCHEMA, "FULL")
        except sqlite3.DatabaseError:
            dest = set_aside(self.db_path)
            log.exception("could not open %s - set aside as %s", self.db_path, dest)
            self.load_problem = (
                f"The trusted-keys database was damaged and was set aside as '{os.path.basename(dest)}' "
                "(nothing was deleted). Contacts will be pinned again on their next connection - compare "
                "fingerprints again before trusting them."
            )
            return open_db(self.db_path, _SCHEMA, "FULL")

    def _load(self) -> None:
        try:
            rows = self._db.execute(
                "SELECT handle,pub,first_seen,verified,verified_at,tag,rotated_at,pend_pub,pend_seen FROM trust"
            ).fetchall()
        except sqlite3.DatabaseError:
            log.exception("could not read %s", self.db_path)
            return
        for h, pub, first_seen, verified, verified_at, tag, rotated_at, pend_pub, pend_seen in rows:
            e = {"pub": bytes(pub) if pub else b"", "first_seen": first_seen, "verified": bool(verified)}
            if verified_at is not None:
                e["verified_at"] = verified_at
            if tag:
                e["tag"] = tag
            if rotated_at is not None:
                e["rotated_at"] = rotated_at
            if pend_pub:
                e["pending"] = {"pub": bytes(pend_pub), "seen": pend_seen}
            self._d[h] = e
            self._by_acct.setdefault(account_of(h), set()).add(h)

    def _import_old_json(self) -> bool:
        """One-time import of a ``trust.json`` from an older version.  True if anything was imported."""
        done = self._db.execute("SELECT v FROM meta WHERE k='json_imported'").fetchone()
        if done or not os.path.exists(self.path):
            return False
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            log.exception("could not read the old %s", self.path)
            return False
        if not isinstance(data, dict):
            return False
        for h, old in data.items():
            if not isinstance(h, str) or not isinstance(old, dict) or h in self._d:
                continue
            e = {"pub": _blob(old.get("pub")) or b"", "first_seen": old.get("first_seen"), "verified": bool(old.get("verified"))}
            for k in ("verified_at", "tag", "rotated_at"):
                if old.get(k) is not None:
                    e[k] = old[k]
            pend = old.get("pending")
            if isinstance(pend, dict) and _blob(pend.get("pub")):
                e["pending"] = {"pub": _blob(pend["pub"]), "seen": pend.get("seen")}
            self._d[h] = e
            self._by_acct.setdefault(account_of(h), set()).add(h)
        self._persist_all()
        self._db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('json_imported', ?)", (str(time.time()),))
        try:
            os.replace(self.path, self.path + ".migrated")
        except OSError:
            log.warning("could not rename %s after importing it", self.path)
        return False  # already written

    @staticmethod
    def _row(h: str, e: dict) -> tuple:
        p = e.get("pending")
        return (
            h,
            e.get("pub") or None,
            e.get("first_seen"),
            1 if e.get("verified") else 0,
            e.get("verified_at"),
            e.get("tag"),
            e.get("rotated_at"),
            p["pub"] if p else None,
            p.get("seen") if p else None,
        )

    def _persist_all(self) -> None:
        try:
            self._db.execute("BEGIN")
            self._db.executemany(_UPSERT, [self._row(h, e) for h, e in self._d.items()])
            self._db.execute("COMMIT")
        except sqlite3.Error:
            log.exception("could not write %s", self.db_path)
            try:
                self._db.execute("ROLLBACK")
            except sqlite3.Error:
                pass

    def _save(self, name: str) -> None:
        """Commit ONE contact's row (durable when this returns)."""
        self.rev += 1
        if self._closed:
            return  # engine shut down: late callers keep working in memory
        try:
            e = self._d.get(name)
            if e is None:
                self._db.execute("DELETE FROM trust WHERE handle=?", (name,))
            else:
                self._db.execute(_UPSERT, self._row(name, e))
        except sqlite3.Error:
            log.exception("could not write %s", self.db_path)

    def _put(self, name: str, entry: dict) -> None:
        self._d[name] = entry
        self._by_acct.setdefault(account_of(name), set()).add(name)

    def _upgrade_tags(self) -> bool:
        """Tags used to be 6 hex characters, now they are 8.  A short tag that is still the start of the pinned
        key's tag is simply extended; one that is not (the key was rotated since the tag was made - the tag stays
        the same across a signed rotation) is left alone.  Returns True if anything changed."""
        changed = False
        for e in self._d.values():
            tag, pub = e.get("tag"), e.get("pub")
            if not tag or not pub or len(tag) >= IDENTITY_TAG_CHARS:
                continue
            full = identity_tag(pub)
            if full.startswith(tag.upper()):
                e["tag"] = full
                changed = True
        return changed

    def close(self) -> None:
        with self._lock:
            self._closed = True
            try:
                self._db.close()
            except sqlite3.Error:
                pass

    # ---- queries -------------------------------------------------------
    def handles(self) -> list:
        """Every contact handle that has an entry (pinned or not)."""
        with self._lock:
            return list(self._d)

    def handles_of_account(self, account: str) -> list:
        """Every handle with an entry whose account name is ``account`` (a scan-free lookup)."""
        with self._lock:
            return list(self._by_acct.get(account, ()))

    def pinned(self, name: str) -> bytes | None:
        with self._lock:
            e = self._d.get(name)
            return e["pub"] if e and e.get("pub") else None

    def tag(self, name: str) -> str | None:
        """The identity tag of the pinned key. It stays the same across normal (signed) key rotation and
        changes only when the user accepts a different, unproven key."""
        with self._lock:
            e = self._d.get(name)
            if not e or not e.get("pub"):
                return None
            if not e.get("tag"):  # entries written by older versions
                e["tag"] = identity_tag(e["pub"])
                self._save(name)
            return e["tag"]

    def pending(self, name: str) -> bytes | None:
        with self._lock:
            p = (self._d.get(name) or {}).get("pending")
            return p["pub"] if p else None

    def status(self, name: str) -> str:
        with self._lock:
            e = self._d.get(name)
            if e and e.get("pending"):
                return STATUS_CHANGED
            if not e or not e.get("pub"):
                return STATUS_UNKNOWN
            return STATUS_VERIFIED if e.get("verified") else STATUS_UNVERIFIED

    def is_verified(self, name: str) -> bool:
        return self.status(name) == STATUS_VERIFIED

    def info(self, name: str) -> dict:
        """A snapshot for the GUI."""
        with self._lock:
            e = dict(self._d.get(name) or {})
        pub = e.get("pub") or None
        pend = e["pending"]["pub"] if e.get("pending") else None
        return {
            "status": self.status(name),
            "tag": self.tag(name),
            "fingerprint": fingerprint(pub),
            "pending_fingerprint": fingerprint(pend) if pend else None,
            "first_seen": e.get("first_seen"),
            "verified_at": e.get("verified_at"),
            "rotated_at": e.get("rotated_at"),
        }

    def names(self):
        with self._lock:
            return list(self._d)

    # ---- updates -------------------------------------------------------
    def observe(self, name: str, pub: bytes, rotated: bool = False) -> str:
        """Record a key that has ALREADY passed the identity check.

        Returns "new" (pinned for the first time), "same" or "rotated"."""
        with self._lock:
            e = self._d.get(name)
            if not e or not e.get("pub"):
                self._put(name, {"pub": bytes(pub), "first_seen": time.time(), "verified": False, "tag": identity_tag(pub)})
                self._save(name)
                return "new"
            if e["pub"] == pub:
                return "same"
            if not rotated:
                raise ValueError("observe() of a different key requires a verified rotation proof")
            e["pub"] = bytes(pub)
            e["rotated_at"] = time.time()
            e.pop("pending", None)
            self._save(name)
            return "rotated"

    def record_change(self, name: str, new_pub: bytes) -> bool:
        """Remember that `name` presented an unproven, different key.

        Returns True only the FIRST time this particular new key is seen, so the
        GUI warns once instead of on every (automatic) reconnect attempt."""
        with self._lock:
            e = self._d.get(name)
            if not e or not e.get("pub"):
                # nothing pinned yet (the old key only came from a LAN broadcast): pin nothing, just warn once
                if e is None:
                    e = {"pub": b"", "first_seen": time.time(), "verified": False}
                    self._put(name, e)
            if e.get("pending"):
                # keep the FIRST unproven key until the user has decided: a stranger who keeps reconnecting with
                # new keys must neither flood the user with warnings nor replace the key being checked
                return False
            e["pending"] = {"pub": bytes(new_pub), "seen": time.time()}
            self._save(name)
            return True

    def accept_pending(self, name: str) -> bytes | None:
        """The user chose "Trust new key": pin it, and require re-verification."""
        with self._lock:
            e = self._d.get(name)
            p = (e or {}).get("pending")
            if not p:
                return None
            e["pub"] = p["pub"]
            e["tag"] = identity_tag(p["pub"])  # a DIFFERENT key = a different identity tag
            e["verified"] = False
            e["verified_at"] = None
            e.pop("pending", None)
            self._save(name)
            return e["pub"]

    def dismiss_pending(self, name: str) -> None:
        """The user chose "Keep the old key": forget the warning (the new key stays refused)."""
        with self._lock:
            e = self._d.get(name)
            if e and e.pop("pending", None) is not None:
                self._save(name)

    def set_verified(self, name: str, flag: bool) -> bool:
        with self._lock:
            e = self._d.get(name)
            if not e or not e.get("pub") or e.get("pending"):
                return False
            e["verified"] = bool(flag)
            e["verified_at"] = time.time() if flag else None
            self._save(name)
            return True

    def forget(self, name: str) -> None:
        with self._lock:
            if self._d.pop(name, None) is not None:
                s = self._by_acct.get(account_of(name))
                if s is not None:
                    s.discard(name)
                    if not s:
                        del self._by_acct[account_of(name)]
                self._save(name)

    def bulk_load(self, pubs: dict) -> int:
        """Pin many contacts in ONE transaction (``{handle: key bytes}``; used for imports and tests).  Contacts
        that already have a pinned key are left alone.  Returns how many were added."""
        added = 0
        with self._lock:
            now = time.time()
            for h, pub in pubs.items():
                e = self._d.get(h)
                if e and e.get("pub"):
                    continue
                self._put(h, {"pub": bytes(pub), "first_seen": now, "verified": False, "tag": identity_tag(pub)})
                added += 1
            self.rev += 1
            self._persist_all()
        return added
