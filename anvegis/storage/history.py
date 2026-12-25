"""Local-only chat history, stored in ONE SQLite file (``history.db``) with one ENCRYPTED row per message.

* Every message is one row ``(conversation, id, seq, blob)``.  ``blob`` = AES-256-GCM of the message (JSON, zlib
  for the longer ones) under the local history key (which never leaves this PC).  The conversation and the id are
  authenticated too, so a row cannot be moved to another chat or another message.  Nothing readable is stored
  in the database except the conversation key (the contact handle / group id), the message id and the order.
* A change writes ONLY the rows that changed (a new message, a receipt tick, an edit): the cost no longer grows
  with the size of the chat. 
* Receipt updates arrive in bursts, so writes are debounced by a small background flusher
  (``ANVEGIS_HISTORY_FLUSH_S``); :meth:`HistoryStore.flush` is called on shutdown.  The flusher takes a snapshot of
  what changed while holding the in-memory lock for a moment, and does the disk work WITHOUT that lock, so the
  GUI and the network threads are not blocked by a slow disk.
* Older versions kept one ``<contact>.dat`` file per chat.  Such a file is imported into the database the first
  time its chat is opened (one transaction) and then renamed to ``<contact>.dat.migrated`` - it is never deleted.

Every entry has a unique id so delivery/read receipts can find it::

    common     {"id","sender","text","ts"}              (+ "kind":"file", "filepath","size" ...)
    my message "st": {peer: {"s": sent_ts, "d": delivered_ts, "r": read_ts, "v": verified, "f": fail}}
    incoming   "rts": received_ts, "rs": read-receipt-sent flag, "v": sha256 verified

Nothing is ever overwritten blindly: a database that cannot be opened as a database is moved aside as
``history.db.corrupt-<time>``; a row that cannot be decrypted (wrong key restored) is left untouched in the file
and skipped; a chat whose rows cannot be read right now keeps new messages in memory and writes nothing until it
can be read and merged.  Either way the user is told (``on_problem``).
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
import zlib
from collections.abc import Callable

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from anvegis.config.settings import Settings, get_settings
from anvegis.domain.ids import GROUP_HISTORY_PREFIX, new_id

from .paths import get_history_dir, safe_filename, unique_filename, write_private
from .sqlite_util import open_db, set_aside

log = logging.getLogger(__name__)

NONCE_BYTES = 12
KEY_BITS = 256
DB_NAME = "history.db"
COMPRESS_OVER = 256  # a row is compressed only when its JSON is longer than this (short rows do not shrink)
SCHEMA = """
CREATE TABLE IF NOT EXISTS msgs (
    conv TEXT NOT NULL,
    id   TEXT NOT NULL,
    seq  INTEGER NOT NULL,
    blob BLOB NOT NULL,
    PRIMARY KEY (conv, id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS msgs_order ON msgs (conv, seq);
"""


def load_or_create_history_key(history_dir: str, vault=None) -> bytes:
    """The key that encrypts the chat history. With app lock on it comes out of the (PIN-encrypted)
    vault; otherwise it is the plain ``_local.key`` file."""
    if vault is not None and vault.enabled:
        key = vault.get("history_key")
        if key:
            return key
        key = AESGCM.generate_key(bit_length=KEY_BITS)
        vault.set("history_key", key)
        return key
    key_path = os.path.join(history_dir, "_local.key")
    if os.path.exists(key_path):
        with open(key_path, "rb") as f:
            return f.read()
    key = AESGCM.generate_key(bit_length=KEY_BITS)
    write_private(key_path, key)
    return key


class HistoryStore:
    """Chat history of one account.

    Lock order (always in this direction, never the reverse): ``_flush_lock`` -> ``_lock`` -> ``_db_lock``.
    ``_lock`` guards the in-memory conversations, ``_db_lock`` the SQLite connection, ``_flush_lock`` makes
    "take a snapshot of the changes + write it" one step, so two flushes can never write out of order."""

    def key_file_path(self) -> str:
        return os.path.join(self.dir, "_local.key")

    def write_plain_key(self) -> None:
        """App lock switched off: write the history key back as a plain file."""
        write_private(self.key_file_path(), self.key)

    def __init__(self, my_name: str, settings: Settings | None = None, vault=None):
        cfg = (settings or get_settings()).storage
        self._flush_interval = cfg.history_flush_interval
        self._compress_level = cfg.history_compress_level
        self.my_name = my_name
        self.dir = get_history_dir(my_name)
        self.db_path = os.path.join(self.dir, DB_NAME)
        self.key = load_or_create_history_key(self.dir, vault)
        self.aes = AESGCM(self.key)
        self._cache: dict = {}  # conversation key -> list[dict]
        self._ids: dict = {}  # conversation key -> {message id: entry} (O(1) has_id / find)
        self._seq: dict = {}  # conversation key -> {message id: stored order number}
        self._next: dict = {}  # conversation key -> next order number to hand out
        self._dirty: dict = {}  # conversation key -> ids of entries whose row must be (re)written
        self._dirty_all: set = set()  # conversations whose every row must be (re)written (e.g. just recovered)
        self._deleted: dict = {}  # conversation key -> ids whose row must be removed
        self._read_failed: set = set()  # conversations whose rows could not be read: never write them
        self.problems: list = []  # human-readable problems (also pushed through ``on_problem``)
        self.on_problem: Callable[[str], None] | None = None
        self._lock = threading.RLock()
        self._flush_lock = threading.Lock()
        self._db_lock = threading.RLock()
        self._db: sqlite3.Connection | None = None
        self._db_reported = False
        self._closed = False
        self._flusher: threading.Thread | None = None
        self.ttl_for: Callable[[str], int] | None = None  # conversation -> disappearing-message timer (0 = off)

    # ---- paths of the OLD per-chat files (still read once, to migrate them) ----
    def _path_for(self, contact: str) -> str:
        if contact.startswith(GROUP_HISTORY_PREFIX):
            group_id = contact[len(GROUP_HISTORY_PREFIX) :]
            groups_dir = os.path.join(self.dir, "groups")
            os.makedirs(groups_dir, exist_ok=True)
            return os.path.join(groups_dir, f"{safe_filename(group_id)}.dat")
        return os.path.join(self.dir, f"{unique_filename(contact)}.dat")

    def _adopt_legacy_file(self, contact: str, path: str) -> None:
        """Older versions named a chat file after the name with odd characters REMOVED ("Amit!" -> "Amit.dat").
        If ``contact`` now needs a different file name, move the old file over - but only when everything in it
        really belongs to this contact (so another person who ended up in that file can never take it over)."""
        old = os.path.join(self.dir, f"{safe_filename(contact)}.dat")
        if old == path or os.path.exists(path) or not os.path.exists(old):
            return
        try:
            with open(old, "rb") as f:
                blob = f.read()
            raw = zlib.decompress(self.aes.decrypt(blob[:NONCE_BYTES], blob[NONCE_BYTES:], None))
            senders = {e.get("sender") for e in json.loads(raw.decode("utf-8"))}
        except Exception:  # noqa: BLE001 - unreadable: leave it alone
            return
        if senders and senders <= {contact, self.my_name, "System"}:
            try:
                os.replace(old, path)
            except OSError:
                log.warning("could not move %s to %s", old, path)

    # ---- the database ----
    def _report(self, message: str) -> None:
        self.problems.append(message)
        if self.on_problem is not None:
            try:
                self.on_problem(message)
            except Exception:  # noqa: BLE001 - reporting must never break loading
                log.exception("history problem callback failed")

    def _db_or_none(self) -> sqlite3.Connection | None:
        """The open database, opening it on first use.  ``None`` = it cannot be used right now (the history stays
        in memory and is written as soon as it can be).  A file that is not a database at all is moved aside."""
        with self._db_lock:
            if self._db is not None:
                return self._db
            if self._closed:
                return None
            try:
                self._db = open_db(self.db_path, SCHEMA)
            except sqlite3.DatabaseError as e:
                if isinstance(e, sqlite3.OperationalError):  # locked / cannot open: maybe only for now
                    log.exception("could not open %s", self.db_path)
                    if not self._db_reported:
                        self._db_reported = True
                        self._report(
                            "The chat history database cannot be opened right now. New messages are kept in memory "
                            "and will be saved as soon as it can be opened."
                        )
                    return None
                log.exception("history database %s is damaged", self.db_path)
                try:
                    dest = set_aside(self.db_path)
                except OSError:
                    self._report("The chat history database is damaged and could not be moved aside. It is not used.")
                    return None
                self._report(
                    f"The chat history database is damaged. It was kept as '{os.path.basename(dest)}' (nothing was "
                    "deleted) and the chats start with a fresh history."
                )
                try:
                    self._db = open_db(self.db_path, SCHEMA)
                except sqlite3.DatabaseError:
                    log.exception("could not create a new history database")
                    return None
            return self._db

    # ---- one row <-> one entry ----
    @staticmethod
    def _aad(conv: str, mid: str) -> bytes:
        return conv.encode("utf-8", "surrogatepass") + b"\x00" + mid.encode("utf-8", "surrogatepass")

    def _seal(self, conv: str, entry: dict) -> bytes:
        raw = json.dumps(entry).encode("utf-8")
        compressed = len(raw) > COMPRESS_OVER
        if compressed:
            raw = zlib.compress(raw, level=self._compress_level)
        nonce = os.urandom(NONCE_BYTES)
        return bytes([1 if compressed else 0]) + nonce + self.aes.encrypt(nonce, raw, self._aad(conv, entry["id"]))

    def _open(self, conv: str, mid: str, blob: bytes) -> dict:
        blob = bytes(blob)
        compressed, nonce, ct = blob[0] == 1, blob[1 : 1 + NONCE_BYTES], blob[1 + NONCE_BYTES :]
        raw = self.aes.decrypt(nonce, ct, self._aad(conv, mid))
        if compressed:
            raw = zlib.decompress(raw)
        entry = json.loads(raw.decode("utf-8"))
        if not isinstance(entry, dict):
            raise ValueError("a history row is not a message")
        return entry

    def _read_rows(self, conv: str) -> tuple[list, int, int]:
        """``([(entry, seq), ...] in order, number of rows that could not be decrypted, highest seq in the file)``.
        Raises ``sqlite3.Error`` when the database cannot be read."""
        db = self._db_or_none()
        if db is None:
            raise sqlite3.OperationalError("history database is not available")
        with self._db_lock:
            rows = db.execute("SELECT id, seq, blob FROM msgs WHERE conv=? ORDER BY seq", (conv,)).fetchall()
            top = db.execute("SELECT MAX(seq) FROM msgs WHERE conv=?", (conv,)).fetchone()[0]
        out, bad = [], 0
        for mid, seq, blob in rows:
            try:
                e = self._open(conv, mid, blob)
            except Exception:  # noqa: BLE001 - wrong key / damaged row: left untouched in the file, skipped here
                bad += 1
                continue
            e["id"] = mid
            out.append((e, seq))
        return out, bad, (-1 if top is None else int(top))

    def _read_legacy_file(self, path: str) -> list:
        """Decrypt and parse one OLD ``.dat`` chat file. Raises OSError (I/O) or another exception (damaged / wrong key)."""
        with open(path, "rb") as f:
            blob = f.read()
        nonce, ct = blob[:NONCE_BYTES], blob[NONCE_BYTES:]
        raw = zlib.decompress(self.aes.decrypt(nonce, ct, None))
        entries = json.loads(raw.decode("utf-8"))
        if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
            raise ValueError("history file does not contain a list of messages")
        return entries

    @staticmethod
    def _retire_legacy(path: str) -> None:
        """The old file has been imported: keep it as ``<name>.migrated`` (never delete it)."""
        dest = path + ".migrated"
        n = 1
        while os.path.exists(dest):
            n += 1
            dest = f"{path}.migrated{n}"
        try:
            os.replace(path, dest)
        except OSError:
            log.warning("could not rename %s after importing it", path)

    # ---- load ----
    def load(self, contact: str) -> list:
        """Return the (live, cached) entry list of a conversation."""
        with self._lock:
            if contact in self._cache:
                return self._cache[contact]
            self._load_into_cache(contact)
            return self._cache[contact]

    def _install(self, contact: str, entries: list, seqs: dict, nxt: int) -> None:
        self._cache[contact] = entries
        self._ids[contact] = {e["id"]: e for e in entries}
        self._seq[contact] = seqs
        self._next[contact] = nxt

    def _load_into_cache(self, contact: str, quiet: bool = False) -> None:
        report = (lambda m: None) if quiet else self._report
        legacy = self._path_for(contact)
        try:
            rows, bad, top = self._read_rows(contact)
        except sqlite3.Error:
            log.exception("could not read the history of %s", contact)
            self._read_failed.add(contact)
            report(
                "A chat history cannot be read right now. New messages are kept in memory and will not be saved "
                "until it can be read, so the old history is not overwritten."
            )
            self._install(contact, [], {}, 0)
            return
        if bad and not quiet:
            self._report(
                f"{bad} saved message(s) of one chat could not be decrypted (damaged, or encrypted with a different "
                "key). They were left untouched in the history file and are not shown."
            )
        if rows:
            entries = [e for e, _ in rows]
            self._install(contact, entries, {e["id"]: s for e, s in rows}, top + 1)
            if os.path.exists(legacy):  # imported earlier but the rename was interrupted
                self._retire_legacy(legacy)
            return
        # nothing in the database for this chat: import an OLD per-chat file, if there is one
        if not contact.startswith(GROUP_HISTORY_PREFIX):
            self._adopt_legacy_file(contact, legacy)
        entries = []
        if os.path.exists(legacy):
            try:
                entries = self._read_legacy_file(legacy)
            except OSError:  # could not even read the bytes (locked, permissions...): maybe only for now
                log.exception("could not read history file %s", legacy)
                self._read_failed.add(contact)
                report(
                    f"Chat history '{os.path.basename(legacy)}' cannot be read right now. New messages are kept in "
                    "memory and will not be saved until it can be read, so the old history is not overwritten."
                )
                self._install(contact, [], {}, max(top, -1) + 1)
                return
            except Exception:  # noqa: BLE001 - damaged, or encrypted with a different key
                log.exception("could not decrypt/parse history file %s", legacy)
                self._set_aside_legacy(contact, legacy)
                entries = []
        seen: set = set()
        for e in entries:  # very old files, or duplicated ids: every entry needs its own id
            if not e.get("id") or e["id"] in seen:
                e["id"] = new_id()
            seen.add(e["id"])
        seqs = {e["id"]: top + 1 + i for i, e in enumerate(entries)}
        self._install(contact, entries, seqs, top + 1 + len(entries))
        if entries and os.path.exists(legacy):
            if self._write_rows_now(contact, entries, seqs):
                self._retire_legacy(legacy)
            else:  # database not available: keep the old file where it is, and write the rows later
                self._dirty_all.add(contact)
                self._mark_flusher()

    def _write_rows_now(self, contact: str, entries: list, seqs: dict) -> bool:
        """Import a whole chat in ONE transaction (all or nothing).  False = could not."""
        db = self._db_or_none()
        if db is None:
            return False
        rows = [(contact, e["id"], seqs[e["id"]], self._seal(contact, e)) for e in entries]
        with self._db_lock:
            try:
                db.execute("BEGIN IMMEDIATE")
                db.executemany(
                    "INSERT INTO msgs(conv,id,seq,blob) VALUES(?,?,?,?) "
                    "ON CONFLICT(conv,id) DO UPDATE SET blob=excluded.blob",
                    rows,
                )
                db.execute("COMMIT")
            except sqlite3.Error:
                log.exception("could not import the old history of %s", contact)
                try:
                    db.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                return False
        return True

    def _set_aside_legacy(self, contact: str, path: str) -> None:
        """Move an unreadable OLD file out of the way (it is never deleted or overwritten)."""
        dest = f"{path}.corrupt-{int(time.time())}"
        n = 1
        while os.path.exists(dest):
            n += 1
            dest = f"{path}.corrupt-{int(time.time())}-{n}"
        try:
            os.replace(path, dest)
        except OSError:
            log.exception("could not set aside %s", path)
            self._report(
                f"Chat history '{os.path.basename(path)}' is damaged (or was encrypted with a different key) and "
                "could not be moved aside. It was not imported and will not be touched."
            )
            return
        self._report(
            f"Chat history '{os.path.basename(path)}' is damaged (or was encrypted with a different key). "
            f"It was kept as '{os.path.basename(dest)}' (nothing was deleted) and this chat starts with a "
            "fresh history."
        )

    def _retry_read(self, contact: str) -> bool:
        """A conversation that could not be read earlier: read it again (this also imports an old ``.dat`` file
        that was waiting) and merge the messages that arrived meanwhile.  True = safe to write now."""
        live = self._cache.get(contact)
        if live is None:
            live = []
        before = (self._cache.get(contact), self._ids.get(contact), self._seq.get(contact), self._next.get(contact))
        self._read_failed.discard(contact)
        self._load_into_cache(contact, quiet=True)
        if contact in self._read_failed:  # still unreadable: put everything back, write nothing
            for store, value in zip((self._cache, self._ids, self._seq, self._next), before):
                if value is not None:
                    store[contact] = value
            return False
        fresh = self._cache[contact]
        seen = {e["id"] for e in fresh}
        seqs, nxt = self._seq[contact], self._next[contact]
        extra = [e for e in live if e.get("id") not in seen]
        for e in extra:  # only in memory so far: give it a place in the file and write it
            seqs[e["id"]] = nxt
            nxt += 1
            self._dirty.setdefault(contact, set()).add(e["id"])
        live[:] = fresh + extra  # the SAME list object: windows that hold it see the recovered history
        self._cache[contact] = live
        self._ids[contact] = {e["id"]: e for e in live}
        self._next[contact] = nxt
        return True

    def snapshot(self, contact: str) -> list:
        """A private copy of a conversation for rendering on another thread.

        :meth:`load` hands out the live list that engine threads keep changing; iterating it from the GUI thread
        can race with them. The copy is taken under the lock (entries plus their ``st`` / ``rx`` sub-dicts), so
        the caller can read it freely. Use :meth:`load` only when you need to modify the real list.
        """
        with self._lock:
            out = []
            for e in self.load(contact):
                c = dict(e)
                for k in ("st", "rx"):
                    if isinstance(c.get(k), dict):
                        c[k] = {a: (dict(b) if isinstance(b, dict) else b) for a, b in c[k].items()}
                out.append(c)
            return out

    def conversations(self) -> list:
        """Every conversation key that has saved messages in the database (contact handles and group keys)."""
        db = self._db_or_none()
        if db is None:
            return []
        try:
            with self._db_lock:
                return [r[0] for r in db.execute("SELECT DISTINCT conv FROM msgs").fetchall()]
        except sqlite3.Error:
            log.exception("could not list the conversations")
            return []

    # ---- writing ----
    def _mark_flusher(self) -> None:
        if self._flusher is None and not self._closed:
            self._flusher = threading.Thread(target=self._flush_loop, daemon=True, name="history-flush")
            self._flusher.start()

    def _mark_dirty(self, contact: str, mid: str | None = None) -> None:
        """A row (``mid``) - or, without ``mid``, every row of the chat - must be written at the next flush."""
        if mid is None:
            self._dirty_all.add(contact)
        else:
            self._dirty.setdefault(contact, set()).add(mid)
        self._mark_flusher()

    def _flush_loop(self) -> None:
        while not self._closed:
            time.sleep(self._flush_interval)
            try:
                self.flush()
            except Exception:  # noqa: BLE001 - the flusher must survive anything
                log.exception("history flush failed")

    def flush(self) -> None:
        """Write every change to disk now."""
        with self._flush_lock:
            self._flush_locked()

    def _flush_locked(self) -> None:
        # 1. take a snapshot of what changed (short, under the memory lock): seal the changed rows
        with self._lock:
            convs = set(self._dirty) | set(self._dirty_all) | set(self._deleted)
            if not convs or self._db_or_none() is None:
                return  # nothing to do, or the database is unavailable: the changes stay queued
            ops, dirty_all = [], self._dirty_all
            dirty, deleted = self._dirty, self._deleted
            self._dirty, self._dirty_all, self._deleted = {}, set(), {}
            for conv in convs:
                if conv in self._read_failed and not self._retry_read(conv):
                    self._dirty.setdefault(conv, set()).update(dirty.get(conv, ()))  # try again later
                    self._dirty_all.update({conv} & dirty_all)
                    self._deleted.setdefault(conv, set()).update(deleted.get(conv, ()))
                    continue
                if conv in self._dirty_all:  # an import that had to wait for the database
                    dirty_all.add(conv)
                    self._dirty_all.discard(conv)
                if conv in self._dirty:  # _retry_read queued the messages that were only in memory
                    dirty.setdefault(conv, set()).update(self._dirty.pop(conv))
                ids_map, seqs = self._ids.get(conv, {}), self._seq.setdefault(conv, {})
                want = set(ids_map) if conv in dirty_all else set(dirty.get(conv, ()))
                dels = set(deleted.get(conv, ()))
                ups = []
                if any(m not in seqs and m in ids_map for m in want):  # (not expected) keep the list order
                    for e in self._cache.get(conv, ()):
                        if e["id"] in want and e["id"] not in seqs:
                            seqs[e["id"]] = self._next.get(conv, 0)
                            self._next[conv] = seqs[e["id"]] + 1
                for mid in want:
                    entry = ids_map.get(mid)
                    if entry is None:
                        dels.add(mid)
                        continue
                    ups.append((conv, mid, seqs[mid], self._seal(conv, entry)))
                ops.append((conv, ups, dels, want))
        if not ops:
            return
        # 2. the disk work, WITHOUT the memory lock
        try:
            self._write_ops(ops)
        except (sqlite3.Error, OSError):
            log.exception("could not write the history")
            with self._lock:  # keep everything queued for the next flush
                for conv, _ups, dels, want in ops:
                    self._dirty.setdefault(conv, set()).update(want)
                    self._deleted.setdefault(conv, set()).update(dels)

    def _write_ops(self, ops: list) -> None:
        db = self._db_or_none()
        if db is None:
            raise sqlite3.OperationalError("history database is not available")
        with self._db_lock:
            db.execute("BEGIN IMMEDIATE")
            try:
                for conv, ups, dels, _want in ops:
                    if dels:
                        db.executemany("DELETE FROM msgs WHERE conv=? AND id=?", [(conv, i) for i in dels])
                    if ups:
                        db.executemany(
                            "INSERT INTO msgs(conv,id,seq,blob) VALUES(?,?,?,?) "
                            "ON CONFLICT(conv,id) DO UPDATE SET blob=excluded.blob",
                            ups,
                        )
                db.execute("COMMIT")
            except BaseException:
                try:
                    db.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise

    def close(self) -> None:
        """Write everything and close the database (called when the engine shuts down)."""
        try:
            self.flush()
        finally:
            with self._db_lock:
                self._closed = True
                if self._db is not None:
                    try:
                        self._db.close()
                    except sqlite3.Error:
                        pass
                    self._db = None

    # ---- API ----
    def append(self, contact: str, sender: str, text: str, filepath: str | None = None, **extra) -> dict:
        with self._lock:
            entries = self.load(contact)
            entry = {
                "id": extra.pop("id", None) or new_id(),
                "sender": sender,
                "text": text,
                "ts": extra.pop("ts", None) or time.time(),
            }
            if filepath:
                entry["filepath"] = filepath
            entry.update(extra)
            if self.ttl_for is not None and sender != "System" and "exp" not in entry:
                ttl = self.ttl_for(contact)
                if ttl > 0:  # disappearing messages: this one has a lifetime from now on
                    entry["exp"] = entry["ts"] + ttl
            entries.append(entry)
            self._ids[contact][entry["id"]] = entry
            self._seq[contact][entry["id"]] = self._next[contact]  # the place in the chat is fixed NOW, in list order
            self._next[contact] += 1
            self._mark_dirty(contact, entry["id"])
            return entry

    def has_id(self, contact: str, msg_id: str) -> bool:
        with self._lock:
            self.load(contact)
            return msg_id in self._ids[contact]

    def find(self, contact: str, msg_id: str) -> dict | None:
        with self._lock:
            self.load(contact)
            return self._ids[contact].get(msg_id)

    def modify(self, contact: str, msg_id: str, fn: Callable[[dict], None]) -> bool:
        """Run ``fn(entry)`` under the lock and schedule a save of that one message."""
        with self._lock:
            e = self.find(contact, msg_id)
            if e is None:
                return False
            fn(e)
            self._mark_dirty(contact, msg_id)
            return True

    def delete_at(self, contact: str, indices: set) -> None:
        """Remove the messages at these positions - from memory now, from disk before this returns."""
        with self._lock:
            entries = self.load(contact)
            gone = [e["id"] for i, e in enumerate(entries) if i in indices]
            entries[:] = [e for i, e in enumerate(entries) if i not in indices]
            self._ids[contact] = {e["id"]: e for e in entries}
            seqs, dirty = self._seq.get(contact, {}), self._dirty.get(contact)
            for mid in gone:
                seqs.pop(mid, None)
                if dirty is not None:
                    dirty.discard(mid)
            self._deleted.setdefault(contact, set()).update(gone)
        if gone:
            self.flush()  # outside the memory lock: a deleted message must really be gone from the file

    def last_entry(self, contact: str) -> dict | None:
        """Most recent non-system entry (for the chat list preview)."""
        with self._lock:
            for e in reversed(self.load(contact)):
                if e.get("sender") != "System":
                    return e
        return None
