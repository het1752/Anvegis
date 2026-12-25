"""Persistent peer cache: each contact's last profile, last-seen time and last known address (so they are
shown properly even before they come online after a restart, and so a person on another subnet is checked
directly at their old address - see ``anvegis.engine.reach``).

Storage: ``<data dir>/Profiles/<account>/peers.db`` (SQLite, one row per contact).  :meth:`PeerCache.save` is given
the whole current picture but writes ONLY the rows that changed, in one transaction - the old ``peers.json`` was
rewritten completely on every link close and every received profile.  ``last_seen`` is stored with one-minute
precision while a contact stays the same otherwise (a heartbeat every few seconds must not cause a write).  An old
``peers.json`` is imported once and renamed to ``peers.json.migrated``."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time

from .paths import get_peers_path
from .sqlite_util import open_db, set_aside

log = logging.getLogger(__name__)

LAST_SEEN_STEP_S = 60.0  # a later last_seen than the stored one is written only if it is at least this much newer

_SCHEMA = """
CREATE TABLE IF NOT EXISTS peers(
  handle TEXT PRIMARY KEY,
  profile TEXT,
  last_seen REAL,
  ip TEXT,
  port INTEGER,
  file_port INTEGER
);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


class PeerCache:
    def __init__(self, my_name: str):
        self.json_path = get_peers_path(my_name)  # the OLD peers.json (one-time import)
        self.path = os.path.join(os.path.dirname(self.json_path), "peers.db")
        self._lock = threading.Lock()
        self._closed = False
        self._last: dict = {}  # handle -> (profile, last_seen, ip, port, file_port) as last written
        self.load_problem = ""
        self._db = self._open()
        self._import_old_json()

    def _open(self) -> sqlite3.Connection:
        try:
            return open_db(self.path, _SCHEMA, "NORMAL")
        except sqlite3.DatabaseError:
            dest = set_aside(self.path)
            log.exception("could not open %s - set aside as %s", self.path, dest)
            self.load_problem = f"The contact cache was damaged and was set aside as '{os.path.basename(dest)}'."
            return open_db(self.path, _SCHEMA, "NORMAL")

    def _import_old_json(self) -> None:
        if self._db.execute("SELECT 1 FROM meta WHERE k='json_imported'").fetchone() or not os.path.exists(self.json_path):
            return
        try:
            with open(self.json_path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            log.exception("could not read the old %s", self.json_path)
            return
        if isinstance(data, dict):
            self.save(data, force=True)
        self._db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('json_imported', ?)", (str(time.time()),))
        try:
            os.replace(self.json_path, self.json_path + ".migrated")
        except OSError:
            log.warning("could not rename %s after importing it", self.json_path)

    def load(self) -> dict:
        """Return ``{name: {"profile": {...}, "last_seen": ts, "ip": ..., "port": ..., "file_port": ...}}`` (empty if missing/corrupt)."""
        out: dict = {}
        try:
            rows = self._db.execute("SELECT handle,profile,last_seen,ip,port,file_port FROM peers").fetchall()
        except sqlite3.DatabaseError:
            log.exception("could not read %s", self.path)
            return {}
        for h, prof, last_seen, ip, port, file_port in rows:
            try:
                profile = json.loads(prof) if prof else {}
            except ValueError:
                profile = {}
            out[h] = {"profile": profile, "last_seen": last_seen, "ip": ip, "port": port, "file_port": file_port}
            self._last[h] = (profile, last_seen, ip, port, file_port)
        return out

    def save(self, data: dict, force: bool = False) -> int:
        """Write what differs from the last write (``force`` = also the small ``last_seen`` changes).  Contacts
        missing from ``data`` are deleted.  Returns the number of rows written."""
        with self._lock:
            if self._closed:
                return 0
            upserts, last = [], self._last
            new_last = {}
            for h, d in data.items():
                row = (d.get("profile") or {}, d.get("last_seen", 0), d.get("ip"), d.get("port"), d.get("file_port"))
                old = last.get(h)
                if old is not None and not force:
                    same_seen = abs((row[1] or 0) - (old[1] or 0)) < LAST_SEEN_STEP_S
                    if same_seen and old[2:] == row[2:] and (old[0] is row[0] or old[0] == row[0]):
                        new_last[h] = old
                        continue
                row = (dict(row[0]),) + row[1:]  # a copy: a later in-place change of the live dict must show up
                new_last[h] = row
                upserts.append((h, json.dumps(row[0]), row[1], row[2], row[3], row[4]))
            gone = [(h,) for h in last if h not in data]
            if not upserts and not gone:
                return 0
            try:
                self._db.execute("BEGIN")
                if upserts:
                    self._db.executemany("INSERT OR REPLACE INTO peers(handle,profile,last_seen,ip,port,file_port) VALUES(?,?,?,?,?,?)", upserts)
                if gone:
                    self._db.executemany("DELETE FROM peers WHERE handle=?", gone)
                self._db.execute("COMMIT")
            except sqlite3.Error:
                log.exception("could not write %s", self.path)
                try:
                    self._db.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                return 0
            self._last = new_last
            return len(upserts) + len(gone)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            try:
                self._db.close()
            except sqlite3.Error:
                pass
