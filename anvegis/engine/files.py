"""Chunk-verified file transfer (own connection per file, sliding window, per-chunk SHA-256 + ACK).

Part of :class:`anvegis.engine.Engine` (a mixin - it relies on state created in
``Engine.__init__``).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import socket
import struct
import threading
import time
from collections import deque
from dataclasses import dataclass, field

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from anvegis.domain.filenames import sanitize_received_filename
from anvegis.domain.ids import group_history_key, new_id
from anvegis.network.sockets import close_socket
from anvegis.protocol import recv_frame, send_frame
from anvegis.protocol.messages import (
    CHUNK_HEADER_BYTES,
    CHUNK_INDEX_BYTES,
    MSG_FILE_ACCEPT,
    MSG_FILE_ACK,
    MSG_FILE_CHUNK,
    MSG_FILE_CHUNK_ACK,
    MSG_FILE_END,
    MSG_FILE_META,
)
from anvegis.security.crypto import (
    KeyMismatchError,
    decrypt_bytes,
    encrypt_bytes,
    name_handshake_connector,
    signed_kex_as_connector,
)

log = logging.getLogger(__name__)

FILE_PROMPT_TIMEOUT_S = 90.0  # how long an incoming file waits for the user's Accept / Decline before it is declined


class _Cancelled(Exception):
    """Raised inside a send when the user cancels the transfer."""


class _Refused(Exception):
    """Raised inside a send when the receiver explicitly rejects the file (permanent, not retried).

    ``later`` = the receiver did not refuse, it just had not answered its prompt: the file stays queued."""

    def __init__(self, message: str, later: bool = False):
        super().__init__(message)
        self.later = later


@dataclass
class _Incoming:
    """State of one file being received."""

    peer: str
    id: str
    filename: str
    size: int
    csize: int
    nchunks: int
    sha: str | None
    path: str
    key: str  # history key: the person, or the group the file was sent to
    gid: str
    start: float
    fh: object = None
    good: set = field(default_factory=set)
    bad: int = 0
    last_emit: float = 0.0


@dataclass
class _Send:
    """State of one file being sent to one person."""

    target: str
    path: str
    filename: str
    size: int
    hkey: str  # history key the entry lives in
    entry: dict
    gid: str
    quiet: bool  # group sends report through the ticks, not through the 1:1 progress bar
    cancel: threading.Event
    nchunks: int = 0


class _AckReader:
    """Background reader of the receiver's replies (per-chunk verdicts and the final verdict)."""

    def __init__(self, conn: socket.socket, aes: AESGCM, max_frame: int):
        self.cond = threading.Condition()
        self.acked: set = set()
        self.nacks: deque = deque()
        self.err: Exception | None = None
        self.final: dict | None = None
        self._conn, self._aes, self._max_frame = conn, aes, max_frame
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        try:
            while True:
                t, b = decrypt_bytes(self._aes, recv_frame(self._conn, self._max_frame))
                with self.cond:
                    if t == MSG_FILE_CHUNK_ACK:
                        i, okflag = struct.unpack(">IB", b)
                        (self.acked.add(i) if okflag else self.nacks.append(i))
                    elif t == MSG_FILE_ACK:
                        self.final = json.loads(b.decode("utf-8"))
                        self.cond.notify_all()
                        return
                    self.cond.notify_all()
        except Exception as ex:  # noqa: BLE001 - any failure is handed to the sending thread
            with self.cond:
                self.err = ex
                self.cond.notify_all()

    def wait_final(self, timeout: float, poll: float) -> dict | None:
        with self.cond:
            end = time.time() + timeout
            while self.final is None and not self.err and time.time() < end:
                self.cond.wait(poll)
            return self.final


class _Pacer:
    """Keeps the send rate at a fraction of the measured link throughput."""

    def __init__(self, samples: int, utilization: float):
        self._recent: list = []
        self._samples, self._utilization = samples, utilization

    def throttle(self, nbytes: int, elapsed: float) -> None:
        self._recent.append(nbytes / max(elapsed, 1e-6))
        if len(self._recent) > self._samples:
            self._recent.pop(0)
        rate = (sum(self._recent) / len(self._recent)) * self._utilization
        need = nbytes / rate
        if elapsed < need:
            time.sleep(need - elapsed)


class FileTransferMixin:
    """Chunk-verified file transfer (own connection per file, sliding window, per-chunk SHA-256 + ACK)."""

    def _handle_incoming_file(self, conn: socket.socket, ip: str):
        try:
            aes, their_name = self._incoming_handshake(conn)
            conn.settimeout(self.cfg.transfer.io_timeout)
        except Exception as e:  # noqa: BLE001 - any handshake failure rejects the connection
            conn.close()
            self._alert_once("rejected-file", f"Rejected an incoming file connection: {e}")
            return
        if self.is_blocked(their_name):  # blocked people cannot send files either
            close_socket(conn)
            return
        if not self._recv_acquire(ip):  # too many receives from this address at once
            close_socket(conn)
            return
        self._mark_alive(their_name, ip)
        try:
            self._receive_file(their_name, conn, aes)
        finally:
            close_socket(conn)
            self._recv_release(ip)

    def _recv_acquire(self, ip: str) -> bool:
        with self._hs_lock:
            if not self._is_local_ip(ip) and self._recv_by_ip.get(ip, 0) >= self.cfg.network.max_pending_per_ip:
                return False
            self._recv_by_ip[ip] = self._recv_by_ip.get(ip, 0) + 1
        return True

    def _recv_release(self, ip: str) -> None:
        with self._hs_lock:
            left = self._recv_by_ip.get(ip, 0) - 1
            if left > 0:
                self._recv_by_ip[ip] = left
            else:
                self._recv_by_ip.pop(ip, None)

    def _create_unique_file(self, filename: str) -> tuple:
        """Create a NEW file in the receive folder and return ``(path, open file)``.

        ``O_EXCL`` makes "does it exist?" and "create it" ONE atomic step, so two transfers with the same
        name can never write into the same file, and an existing file (or a link placed there) is never
        opened or overwritten. If the name is taken, " (1)", " (2)" ... is added."""
        base, ext = os.path.splitext(filename)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        root = os.path.realpath(self.receive_dir)
        n = 0
        while True:
            candidate = filename if n == 0 else f"{base} ({n}){ext}"
            path = os.path.join(self.receive_dir, candidate)
            if os.path.realpath(os.path.dirname(path)) != root:  # (O_EXCL itself refuses an existing link)
                raise ValueError("refusing to write outside the receive folder")
            try:
                fd = os.open(path, flags, 0o666)  # (the umask trims this, as for any normal download)
            except FileExistsError:
                n += 1
                if n > 10000:
                    raise OSError("too many files with that name") from None
                continue
            return path, os.fdopen(fd, "wb")

    # ------------------------------------------------------------------
    # receiving
    # ------------------------------------------------------------------
    def _receive_file(self, name: str, conn: socket.socket, aes: AESGCM):
        """Receive one file: read the offer, accept it, take the chunks, verify, report."""

        def put(t, body=b""):
            send_frame(conn, encrypt_bytes(aes, t, body))

        inc = None
        try:
            mtype, body = decrypt_bytes(aes, recv_frame(conn, self._max_frame))
            if mtype != MSG_FILE_META:
                raise ValueError("expected file header")
            inc = self._accept_offer(name, json.loads(body.decode("utf-8")), put)
            if inc is None:  # refused (or already received); the sender has been told
                return
            self.bridge.file_incoming.emit(name, inc.filename, inc.size)
            while True:
                mtype, body = decrypt_bytes(aes, recv_frame(conn, self._max_frame))
                if mtype == MSG_FILE_CHUNK:
                    self._store_chunk(inc, body, put)
                elif mtype == MSG_FILE_END:
                    inc.fh.close()
                    inc.fh = None
                    self._finish_receive(inc, body, put)
                    return
                else:
                    raise ValueError("unexpected frame during file transfer")
        except Exception as e:  # noqa: BLE001 - every failure aborts this one transfer and is reported
            self._abort_receive(inc, e)
        finally:
            if inc is not None:
                with self._misc_lock:  # the space promised to this transfer is no longer reserved
                    self._recv_reserved = max(0, self._recv_reserved - inc.size)

    def _ask_file_offer(self, name: str, filename: str, size: int, gid: str) -> str:
        """Ask the user (via the GUI) whether to accept a file. Blocks this receive thread.

        Returns "yes", "no" (the user clicked Decline: final) or "unanswered" (nobody answered in time: the
        sender keeps the file queued and offers it again later)."""
        req = new_id()
        entry = [threading.Event(), False]
        with self._offers_lock:
            self._offers[req] = entry
        try:
            self.bridge.file_offer.emit(req, name, filename, size, gid)
            deadline = time.time() + FILE_PROMPT_TIMEOUT_S
            while not entry[0].is_set() and not self._stop.is_set() and time.time() < deadline:
                entry[0].wait(0.5)
            if not entry[0].is_set():
                return "unanswered"
            return "yes" if entry[1] else "no"
        finally:
            with self._offers_lock:
                self._offers.pop(req, None)

    def answer_file_offer(self, req: str, accept: bool) -> None:
        """The user's answer to a ``file_offer`` event (ignored when the offer already timed out)."""
        with self._offers_lock:
            entry = self._offers.get(req)
        if entry is not None:
            entry[1] = bool(accept)
            entry[0].set()

    def file_offer_pending(self, req: str) -> bool:
        with self._offers_lock:
            return req in self._offers

    def _accept_offer(self, name: str, m: dict, put) -> _Incoming | None:
        """Validate the sender's offer. Returns the transfer state after sending ACCEPT, or None if refused."""
        lim, tr = self.cfg.limits, self.cfg.transfer
        filename = sanitize_received_filename(m["filename"])
        size, csize, nchunks = int(m["size"]), int(m["chunk"]), int(m["chunks"])
        if size < 0 or not (tr.chunk_size_min <= csize <= tr.chunk_size_max) or nchunks != (size + csize - 1) // csize:
            raise ValueError("bad file header")
        gid = str(m.get("g") or "")[: lim.message_id_max]
        hkey = name  # the conversation the file belongs to: the person, or the group it was sent to
        if gid:
            g = self.groups.get(gid)
            if not g or name not in g["members"]:
                put(MSG_FILE_ACCEPT, json.dumps({"ok": False, "reason": "not a member of that group"}).encode())
                return None
            hkey = group_history_key(gid)
        fid = str(m.get("id") or new_id())[: lim.message_id_max]
        if self.history.has_id(hkey, fid):
            # A re-send of a file we already have (e.g. our ACK got lost): do not store a second copy.
            put(MSG_FILE_ACCEPT, json.dumps({"ok": False, "dup": True, "reason": "already received"}).encode())
            return None
        if size > self.max_file_bytes:  # the limit the user chose in Settings (default 50 GB)
            reason = f"file is larger than the receiver's limit ({self.max_file_bytes / 1024**3:g} GB)"
            put(MSG_FILE_ACCEPT, json.dumps({"ok": False, "reason": reason}).encode())
            self.bridge.file_failed.emit(name, "recv", filename, reason)
            return None
        answer = "yes" if self.auto_accept_files else self._ask_file_offer(name, filename, size, gid)
        if answer != "yes":
            # Nothing has been reserved or written yet. A Decline is final; "no answer" lets the sender try again later.
            later = answer == "unanswered"
            reason = "the receiver has not answered yet" if later else "the receiver did not accept the file"
            put(MSG_FILE_ACCEPT, json.dumps({"ok": False, "reason": reason, "later": later}).encode())
            return None
        with self._misc_lock:
            # transfers already running have promised their space too: they have not written it all yet
            free = shutil.disk_usage(self.receive_dir).free - self._recv_reserved
            if free < size + tr.disk_reserve_mb * 1024 * 1024:
                enough = False
            else:
                enough = True
                self._recv_reserved += size
        if not enough:
            put(MSG_FILE_ACCEPT, json.dumps({"ok": False, "reason": "not enough disk space"}).encode())
            self.bridge.file_failed.emit(name, "recv", filename, "not enough disk space")
            return None
        try:
            path, fh = self._create_unique_file(filename)
        except Exception:
            with self._misc_lock:
                self._recv_reserved = max(0, self._recv_reserved - size)
            raise
        inc = _Incoming(
            peer=name, id=fid, filename=filename, size=size, csize=csize, nchunks=nchunks,
            sha=m.get("sha256"), path=path, key=hkey, gid=gid, start=time.time(),
        )  # fmt: skip
        inc.fh = fh  # kept open across the receive loop, closed on END / error
        put(MSG_FILE_ACCEPT, json.dumps({"ok": True}).encode())
        return inc

    def _store_chunk(self, inc: _Incoming, body: bytes, put) -> None:
        idx = struct.unpack(">I", body[:CHUNK_INDEX_BYTES])[0]
        digest, data = body[CHUNK_INDEX_BYTES:CHUNK_HEADER_BYTES], body[CHUNK_HEADER_BYTES:]
        want = inc.csize if idx < inc.nchunks - 1 else inc.size - (inc.nchunks - 1) * inc.csize
        ok = idx < inc.nchunks and len(data) == want and hashlib.sha256(data).digest() == digest
        if not ok:
            inc.bad += 1
        elif idx not in inc.good:
            inc.fh.seek(idx * inc.csize)
            inc.fh.write(data)
            inc.good.add(idx)
        put(MSG_FILE_CHUNK_ACK, struct.pack(">IB", idx, 1 if ok else 0))
        now = time.time()
        if now - inc.last_emit > self.cfg.transfer.progress_interval or len(inc.good) == inc.nchunks:
            verified = min(inc.size, len(inc.good) * inc.csize)
            speed = verified / max(now - inc.start, 1e-6)
            self.bridge.file_progress.emit(inc.peer, "recv", verified, max(inc.size, 1), speed)
            self.bridge.file_chunks.emit(inc.peer, "recv", inc.filename, len(inc.good), inc.nchunks, inc.bad)
            inc.last_emit = now

    def _hash_file(self, path: str) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for blk in iter(lambda: f.read(self.cfg.transfer.verify_block_size), b""):
                h.update(blk)
        return h.hexdigest()

    @staticmethod
    def _sender_sha(end_body: bytes, offered):
        """Whole-file SHA-256 the sender claims: carried in the END frame (new senders), else in the offer."""
        try:
            d = json.loads(end_body.decode("utf-8"))
        except ValueError:  # an older sender: the END frame is just the file name
            return offered
        return d.get("sha256", offered) if isinstance(d, dict) else offered

    def _finish_receive(self, inc: _Incoming, end_body: bytes, put) -> None:
        if len(inc.good) != inc.nchunks:
            put(MSG_FILE_ACK, json.dumps({"ok": False, "chunks_ok": len(inc.good)}).encode())
            try:
                os.remove(inc.path)
            except OSError:
                pass
            self.bridge.file_failed.emit(
                inc.peer, "recv", inc.filename, f"only {len(inc.good)}/{inc.nchunks} chunks arrived"
            )
            return
        whole = self._hash_file(inc.path)
        expected = self._sender_sha(end_body, inc.sha)
        ok = expected is None or whole == expected
        put(MSG_FILE_ACK, json.dumps({"ok": ok, "chunks_ok": len(inc.good), "sha256": whole}).encode())
        if not self.history.has_id(inc.key, inc.id):  # a re-send must not show twice
            self.history.append(
                inc.key, inc.peer, inc.filename, filepath=inc.path, kind="file", size=inc.size, id=inc.id,
                rts=time.time(), rs=False, v=ok, chunks=inc.nchunks, chunks_ok=len(inc.good), fsha=whole,
            )  # fmt: skip
        self.bridge.file_done.emit(inc.peer, "recv", inc.path)
        self.bridge.file_integrity.emit(inc.peer, ok, inc.filename)
        if inc.gid:
            self.bridge.group_message.emit(inc.gid, inc.peer, f"File: {inc.filename}")
        else:
            self.bridge.typing.emit(inc.peer, "", False)
            self.bridge.chat_message.emit(inc.peer, f"File: {inc.filename}")

    def _abort_receive(self, inc: _Incoming | None, exc: Exception) -> None:
        if inc is None:
            return
        if inc.fh is not None:
            try:
                inc.fh.close()
                os.remove(inc.path)  # never leave a half-file behind
            except OSError:
                pass
        reason = (
            "the sender cancelled or the connection was lost"
            if isinstance(exc, (ConnectionError, OSError))
            else str(exc)
        )
        self.bridge.file_failed.emit(inc.peer, "recv", inc.filename, reason)

    def cancel_transfers(self, name: str):
        with self._cancel_lock:
            for ev in self._cancel_events.get(name, ()):
                ev.set()

    def send_files(self, target: str, paths: list):
        """Send files to one person.

        Every file is recorded in the chat first (shown with a clock). If the peer is offline, or the link
        drops mid-transfer, the entry stays pending and is delivered automatically once the peer is back
        (see :meth:`_resend_pending_files`).
        """
        ev = threading.Event()
        with self._cancel_lock:
            self._cancel_events.setdefault(target, set()).add(ev)
        try:
            for p in paths:
                if ev.is_set():
                    break
                entry = self._queue_file(target, p)
                self._run_file_send(target, p, entry, ev)
        finally:
            with self._cancel_lock:
                self._cancel_events.get(target, set()).discard(ev)

    @staticmethod
    def _file_size(path: str) -> int:
        try:
            return os.path.getsize(path)
        except OSError:
            return 0

    def _new_file_entry(self, hkey: str, target: str, path: str) -> dict:
        return self.history.append(
            hkey,
            self.my_name,
            os.path.basename(path),
            filepath=path,
            kind="file",
            size=self._file_size(path),
            st={target: {}},
        )

    def _queue_file(self, target: str, path: str) -> dict:
        """Record an outgoing 1:1 file in the history as pending and return the history entry."""
        entry = self._new_file_entry(target, target, path)
        self.bridge.render_needed.emit(target)
        return entry

    def _run_file_send(self, target: str, path: str, entry: dict, cancel: threading.Event = None) -> bool:
        """Run one 1:1 file send, guarded so the same (file, peer) pair is never sent twice concurrently."""
        token = (entry["id"], target)
        with self._misc_lock:
            if token in self._gfile_inflight:
                return False
            self._gfile_inflight.add(token)
        try:
            return self.send_file(target, path, cancel, target, entry)
        finally:
            with self._misc_lock:
                self._gfile_inflight.discard(token)

    _PENDING_RETRY_ATTEMPTS = 3  # passes over the queue per reconnect
    _PENDING_RETRY_DELAY_S = 3.0  # pause between passes

    def _resend_pending_files(self, name: str):
        """``name`` just connected: deliver the 1:1 files queued for them while they were offline.

        A few passes are made so that a file that hit a short hiccup (peer still starting up) is retried
        without waiting for the next reconnect.
        """
        for attempt in range(self._PENDING_RETRY_ATTEMPTS):
            if attempt:
                time.sleep(self._PENDING_RETRY_DELAY_S)
            if self.is_blocked(name) or not self.get_buddy(name).get("online"):
                return
            left = 0
            for e in list(self.history.load(name)):
                if e.get("kind") != "file" or e.get("sender") != self.my_name or e.get("deleted"):
                    continue
                rec = (e.get("st") or {}).get(name)
                path = e.get("filepath")
                if rec is None or rec.get("d") or rec.get("f") or not path or not os.path.isfile(path):
                    continue
                with self._resending_lock:  # two triggers (announcement + link up) can run this at once: one send per file
                    if e["id"] in self._resending:
                        continue
                    self._resending.add(e["id"])
                try:
                    sent = self._run_file_send(name, path, e)
                finally:
                    with self._resending_lock:
                        self._resending.discard(e["id"])
                if not sent:
                    if e["id"] in self._unanswered:  # asked, not answered: leave it for the next reconnect (no prompt storm)
                        self._unanswered.discard(e["id"])
                    else:
                        left += 1
            if not left:
                return

    def send_file(
        self,
        target: str,
        path: str,
        cancel: threading.Event | None = None,
        group_key: str = "",
        entry: dict | None = None,
        gid: str = "",
    ) -> bool:
        """Send ``path`` to ``target``.

        For a GROUP send (``gid``) the file lives in ONE entry of the group's history (``entry`` in
        ``group_key``) and this call delivers it to one member. In both the 1:1 and the group case, anything
        that cannot be delivered right now (peer offline, unreachable or the link dropped) stays pending and
        is retried when the peer is back. Only permanent problems (refusal, missing file, cancel) fail.
        """
        hkey = group_key or target
        if entry is None:
            entry = self._new_file_entry(hkey, target, path)
            self.bridge.render_needed.emit(hkey)
        ctx = _Send(
            target=target,
            path=path,
            filename=os.path.basename(path),
            size=self._file_size(path),
            hkey=hkey,
            entry=entry,
            gid=gid,
            quiet=bool(gid),
            cancel=cancel or threading.Event(),
        )
        ctx.nchunks = (ctx.size + self.cfg.transfer.chunk_size - 1) // self.cfg.transfer.chunk_size
        if not os.path.isfile(path):
            return self._send_failed(ctx, f"file not found: {path}")
        info = self.get_buddy(target)
        if not info.get("online") or not info.get("ip") or not info.get("file_port"):
            return self._send_failed(ctx, f"{target} is offline.", retry=True)  # queued until they come back
        link = None
        try:
            link = self._connect_for_file(ctx, info)
            return self._transfer(ctx, link)
        except _Cancelled:
            return self._send_failed(ctx, "cancelled")
        except _Refused as e:
            if e.later:  # nobody answered the prompt: not a refusal. Keep it queued; it is offered again on the next reconnect.
                self._unanswered.add(ctx.entry["id"])
                return self._send_failed(ctx, str(e), retry=True)
            return self._send_failed(ctx, str(e))
        except Exception as e:  # noqa: BLE001 - classified below
            return self._send_error(ctx, e)
        finally:
            if link is not None:
                close_socket(link[0])  # shutdown first: the ACK-reader thread is blocked on this socket

    def _send_failed(self, ctx: _Send, reason: str, retry: bool = False) -> bool:
        if retry:
            log.info("file '%s' to %s stays queued: %s", ctx.filename, ctx.target, reason)
            return False  # stays pending (clock): tried again when the peer is back
        self.history.modify(
            ctx.hkey,
            ctx.entry["id"],
            lambda e: e.setdefault("st", {}).setdefault(ctx.target, {}).__setitem__("f", reason),
        )
        if not ctx.quiet:
            self.bridge.file_failed.emit(ctx.target, "send", ctx.filename, reason)
        self.bridge.receipt_updated.emit(ctx.hkey)
        return False

    def _send_error(self, ctx: _Send, e: Exception) -> bool:
        if isinstance(e, KeyMismatchError):
            self._on_key_mismatch(ctx.target, e.their_pub)
        if isinstance(e, ValueError):
            self.bridge.security_alert.emit(f"File send to {ctx.target} refused: {e}")
        # A lost connection or unreachable peer is "try again later", not a failure.
        transient = isinstance(e, OSError) and not isinstance(e, KeyMismatchError)
        if transient and not ctx.quiet:
            # Tell the UI the live transfer stopped (hides the progress bar) without marking it failed.
            self.bridge.file_failed.emit(
                ctx.target, "send", ctx.filename, "connection lost - will resume when they are back"
            )
        return self._send_failed(ctx, str(e) or e.__class__.__name__, retry=transient)

    def _connect_for_file(self, ctx: _Send, info: dict) -> tuple:
        """Dial the peer's file port and run the signed handshake. Returns ``(socket, cipher)``."""
        conn = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            conn.settimeout(self.cfg.network.file_connect_timeout)
            conn.connect((info["ip"], info["file_port"]))
            conn.settimeout(self.cfg.network.handshake_timeout)
            result = signed_kex_as_connector(conn, self.identity, self.expected_identity_pub(ctx.target))
            their_name = name_handshake_connector(conn, result.cipher, self.my_name)
            if their_name != self.account_of(ctx.target):
                raise ValueError(f"connected to '{their_name}' instead of '{self.account_of(ctx.target)}'")
            proven = self._sync_chain(conn, result, their_name)
            handle = self._authorize_peer(their_name, result.their_identity_pub, result.continuity, proven)
            if handle != ctx.target:
                raise ValueError("the device at that address is a different person who uses the same name")
            conn.settimeout(self.cfg.transfer.io_timeout)
        except BaseException:
            close_socket(conn)
            raise
        return conn, result.cipher

    def _transfer(self, ctx: _Send, link: tuple) -> bool:
        """Offer the file, stream the chunks, send END and record the receiver's verdict."""
        conn, aes = link

        def put(t, body=b""):
            send_frame(conn, encrypt_bytes(aes, t, body))

        offer = {
            "id": ctx.entry["id"],
            "filename": ctx.filename,
            "size": ctx.size,
            "chunk": self.cfg.transfer.chunk_size,
            "chunks": ctx.nchunks,
            **({"g": ctx.gid} if ctx.gid else {}),
        }
        put(MSG_FILE_META, json.dumps(offer).encode())
        conn.settimeout(max(self.cfg.transfer.io_timeout, FILE_PROMPT_TIMEOUT_S + 20))  # the receiver may be asking its user
        mtype, body = decrypt_bytes(aes, recv_frame(conn, self._max_frame))
        conn.settimeout(self.cfg.transfer.io_timeout)
        acc = json.loads(body.decode("utf-8")) if mtype == MSG_FILE_ACCEPT else {"ok": False, "reason": "no reply"}
        if acc.get("dup"):  # the receiver already has this exact file: nothing to send, it counts as delivered
            self._record_result(ctx, True)
            return True
        if not acc.get("ok"):
            raise _Refused(f"{ctx.target} refused the file: {acc.get('reason', 'unknown reason')}", later=bool(acc.get("later")))

        reader = _AckReader(conn, aes, self._max_frame)
        whole, total_retries = self._stream_chunks(ctx, put, reader)
        put(MSG_FILE_END, json.dumps({"filename": ctx.filename, "sha256": whole}).encode())
        self.history.modify(
            ctx.hkey,
            ctx.entry["id"],
            lambda e: e.setdefault("st", {}).setdefault(ctx.target, {}).setdefault("s", time.time()),
        )
        self.bridge.receipt_updated.emit(ctx.hkey)
        final = reader.wait_final(self.cfg.transfer.final_ack_timeout, self.cfg.transfer.ack_poll_interval)
        if final is None:
            raise OSError("no confirmation from the receiver")
        ok = bool(final.get("ok"))
        acked = len(reader.acked)
        if not ctx.quiet:
            self.bridge.file_chunks.emit(ctx.target, "send", ctx.filename, acked, ctx.nchunks, total_retries)
        self._record_result(ctx, ok, chunks=ctx.nchunks, chunks_ok=acked, fsha=whole, retries=total_retries)
        if not ctx.quiet:
            self.bridge.file_done.emit(ctx.target, "send", ctx.filename)
            self.bridge.file_integrity.emit(ctx.target, ok, ctx.filename)
        return ok

    def _record_result(self, ctx: _Send, ok: bool, **stats) -> None:
        now = time.time()

        def done(e):
            rec = e.setdefault("st", {}).setdefault(ctx.target, {})
            rec["v"] = ok
            if ok:
                rec["d"] = now
            else:
                rec["f"] = "receiver's whole-file SHA-256 check failed"
            e.update(stats)

        self.history.modify(ctx.hkey, ctx.entry["id"], done)
        self.bridge.receipt_updated.emit(ctx.hkey)

    def _stream_chunks(self, ctx: _Send, put, rd: _AckReader) -> tuple:
        """Sliding-window send of every chunk. Returns ``(whole-file SHA-256 hex, number of re-sent chunks)``.

        The first transmission of each chunk is strictly in order, so the whole-file hash is built on the way
        (one disk pass instead of reading the file once to hash it and once to send it).
        """
        tr = self.cfg.transfer
        hasher, pacer = hashlib.sha256(), _Pacer(tr.throttle_samples, tr.utilization)
        inflight: set = set()
        resend: deque = deque()
        retries: dict = {}
        total_retries, next_idx = 0, 0
        start, last_emit = time.time(), 0.0
        if not ctx.quiet:
            self.bridge.file_progress.emit(ctx.target, "send", 0, max(ctx.size, 1), 0.0)
        with open(ctx.path, "rb") as f:
            while True:
                if ctx.cancel.is_set():
                    raise _Cancelled()
                with rd.cond:
                    if rd.err and rd.final is None:
                        raise rd.err
                    if len(rd.acked) >= ctx.nchunks:
                        break
                    total_retries += self._requeue_nacks(rd, inflight, resend, retries)
                    inflight -= rd.acked
                    can_send = bool(resend) or (next_idx < ctx.nchunks and len(inflight) < tr.window)
                    verified = len(rd.acked)
                    if not can_send:
                        rd.cond.wait(tr.window_wait_interval)
                now = time.time()
                if not ctx.quiet and now - last_emit > tr.progress_interval:
                    vb = min(ctx.size, verified * tr.chunk_size)
                    self.bridge.file_progress.emit(
                        ctx.target, "send", vb, max(ctx.size, 1), vb / max(now - start, 1e-6)
                    )
                    self.bridge.file_chunks.emit(ctx.target, "send", ctx.filename, verified, ctx.nchunks, total_retries)
                    last_emit = now
                if not can_send:
                    continue
                first = not resend  # a chunk that was not sent before (these go out strictly in order)
                if first:
                    idx, next_idx = next_idx, next_idx + 1
                else:
                    idx = resend.popleft()
                f.seek(idx * tr.chunk_size)
                data = f.read(tr.chunk_size)
                if first:
                    hasher.update(data)
                t0 = time.time()
                put(MSG_FILE_CHUNK, struct.pack(">I", idx) + hashlib.sha256(data).digest() + data)
                inflight.add(idx)
                pacer.throttle(len(data), time.time() - t0)
        return hasher.hexdigest(), total_retries

    def _requeue_nacks(self, rd: _AckReader, inflight: set, resend: deque, retries: dict) -> int:
        """Move chunks the receiver rejected back to the send queue (caller holds ``rd.cond``)."""
        limit, n = self.cfg.transfer.chunk_retries, 0
        while rd.nacks:
            i = rd.nacks.popleft()
            retries[i] = retries.get(i, 0) + 1
            if retries[i] > limit:
                raise OSError(f"chunk {i} failed SHA-256 verification {limit} times")
            inflight.discard(i)
            resend.append(i)
            n += 1
        return n

    # ------------------------------------------------------------------
    # files to a GROUP: one message in the group, delivered to every member separately
    # ------------------------------------------------------------------
    def send_group_files(self, gid: str, paths: list):
        for p in paths:
            self.send_group_file(gid, p)

    def send_group_file(self, gid: str, path: str) -> bool:
        info = self.groups.get(gid)
        if not info or not os.path.isfile(path):
            return False
        key = group_history_key(gid)
        members = [m for m in info["members"] if m != self.my_name]
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        entry = self.history.append(
            key,
            self.my_name,
            os.path.basename(path),
            filepath=path,
            kind="file",
            size=size,
            st={m: {} for m in members},
        )
        self.bridge.group_render_needed.emit(gid)
        for m in members:
            self._start_group_file_send(m, path, key, entry, gid)
        return True

    def _start_group_file_send(self, member: str, path: str, key: str, entry: dict, gid: str):
        token = (entry["id"], member)
        with self._misc_lock:
            if token in self._gfile_inflight or self.is_blocked(member):
                return
            self._gfile_inflight.add(token)

        def run():
            try:
                self.send_file(member, path, None, key, entry, gid)
            finally:
                with self._misc_lock:
                    self._gfile_inflight.discard(token)

        threading.Thread(target=run, daemon=True).start()

    def _resend_group_files(self, name: str):
        """``name`` just connected: send them the group files they have not got yet."""
        for gid, g in self.groups.list_all().items():
            if name not in g["members"]:
                continue
            key = group_history_key(gid)
            for e in list(self.history.load(key)):
                if e.get("kind") != "file" or e.get("sender") != self.my_name or e.get("deleted"):
                    continue
                rec = (e.get("st") or {}).get(name)
                if (
                    rec is None
                    or rec.get("d")
                    or rec.get("f")
                    or not e.get("filepath")
                    or not os.path.isfile(e["filepath"])
                ):
                    continue
                self._start_group_file_send(name, e["filepath"], key, e, gid)
