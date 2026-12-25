"""Shared helpers for the two small SQLite files (``trust.db`` and ``peers.db``).

SQLite ships with Python, so there is nothing to install.  Each file is opened in write-ahead-log mode: a change
is one small append, never a rewrite of the whole file, and a crash can only lose a change that was not committed
yet (never corrupt the file).  Files are created owner-only (0o600), like every other key / trust file."""

from __future__ import annotations

import logging
import os
import sqlite3
import time

log = logging.getLogger(__name__)

SIDE_SUFFIXES = ("-wal", "-shm", "-journal")


def open_db(path: str, schema: str, synchronous: str = "FULL") -> sqlite3.Connection:
    """Open (and create) a database at ``path`` with ``schema``.  Raises ``sqlite3.DatabaseError`` when the file
    is not a usable database (the caller sets it aside)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):  # owner-only from the first byte
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=30)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(f"PRAGMA synchronous={synchronous}")
        conn.executescript(schema)
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except BaseException:
        conn.close()
        raise
    return conn


def set_aside(path: str) -> str:
    """Move an unreadable database (and its side files) out of the way; never delete it.  Returns the new name."""
    dest = f"{path}.corrupt-{int(time.time())}"
    n = 1
    while os.path.exists(dest):
        n += 1
        dest = f"{path}.corrupt-{int(time.time())}-{n}"
    os.replace(path, dest)
    for suffix in SIDE_SUFFIXES:
        try:
            os.remove(path + suffix)
        except OSError:
            pass
    return dest


def snapshot(path: str) -> bytes:
    """A consistent copy of a database file (for backups) taken with SQLite's own backup API, so a change that is
    half way through the write-ahead log can never end up torn in the copy."""
    tmp = path + ".snapshot.tmp"
    src = sqlite3.connect(path, timeout=30)
    try:
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    try:
        with open(tmp, "rb") as f:
            return f.read()
    finally:
        for suffix in ("",) + SIDE_SUFFIXES:
            try:
                os.remove(tmp + suffix)
            except OSError:
                pass
