"""Start / stop, TCP listeners and live port changes.

Part of :class:`anvegis.engine.Engine` (a mixin - it relies on state created in
``Engine.__init__``).
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time

from anvegis.network.netutil import is_lan_address
from anvegis.network.sockets import close_socket, make_listener

log = logging.getLogger(__name__)


class LifecycleMixin:
    """Start / stop, TCP listeners and live port changes."""

    def _make_server(self, port: int) -> socket.socket:
        """Bound + listening TCP socket on the configured interface (raises ``OSError`` if taken)."""
        return make_listener(self.cfg.network.bind_host, port, self.cfg.network.listen_backlog)

    PORT_SCAN = 100  # how many ports above the preferred one we try when it is taken

    def _bind_with_fallback(self, preferred: int, taken: set):
        """Bind ``preferred`` or, if it is busy (e.g. a second Anvegis copy on this PC), the next free
        port above it. Returns ``(server, port)`` or ``(None, last_error)``."""
        last = None
        for port in range(preferred, min(preferred + self.PORT_SCAN, 65535) + 1):
            if port in taken:
                continue
            try:
                return self._make_server(port), port
            except OSError as e:
                last = e
        return None, last

    def start(self) -> list:
        """Start listening + discovery. A busy port is NOT an error any more: the next free one is
        used (ports are announced to everybody over UDP anyway). Returns real problems only."""
        errors, self.port_notes, taken = [], [], set()
        for kind in ("chat", "file"):
            preferred = self.chat_port if kind == "chat" else self.file_port
            srv, port = self._bind_with_fallback(preferred, taken)
            if srv is None:
                errors.append(f"{kind} port {preferred} is not available ({getattr(port, 'strerror', None) or port}).")
                continue
            taken.add(port)
            if port != preferred:
                self.port_notes.append(f"{kind} port {preferred} was busy - using {port} instead")
                if kind == "chat":
                    self.chat_port = port
                else:
                    self.file_port = port
            self._install_server(kind, srv)
        for fn in (
            self._broadcaster_loop,
            self._discovery_listener_loop,
            self._maintenance_loop,
            self._expiry_loop,
            self._reach_loop,
        ):
            threading.Thread(target=fn, daemon=True).start()
        return errors

    def listening(self) -> dict:
        with self._servers_lock:
            return {"chat": "chat" in self._servers, "file": "file" in self._servers}

    def flush_state(self):
        """Write everything that is only in memory (history, contact cache) to disk now."""
        self.history.flush()
        self._save_peers(now=True)

    def shutdown(self):
        self._send_bye()
        self._stop.set()
        self._wake.set()
        self._reach_wake.set()
        with self._udp_out_lock:
            if self._udp_out is not None:
                try:
                    self._udp_out.close()
                except OSError:
                    pass
                self._udp_out = None
        with self._servers_lock:
            servers, self._servers = list(self._servers.values()), {}
        for s in servers:
            close_socket(s)
        with self.active_lock:
            links, self.active = list(self.active.values()), {}
        for peer_link in links:
            peer_link.close()
        self.history.close()  # writes what is left and closes the database
        self._save_peers(now=True)
        self._peer_cache.close()
        self.trust.close()

    def _install_server(self, kind: str, srv: socket.socket):
        with self._servers_lock:
            old = self._servers.get(kind)
            self._servers[kind] = srv
        if old is not None:
            close_socket(old)
        handler = self._handle_incoming_chat if kind == "chat" else self._handle_incoming_file
        threading.Thread(target=self._accept_loop, args=(kind, srv, handler), daemon=True).start()

    def set_ports(self, chat_port: int, file_port: int):
        if chat_port == file_port:
            return False, "The chat port and the file port must be different."
        new, trying = {}, None
        try:
            for kind, port, current in (("chat", chat_port, self.chat_port), ("file", file_port, self.file_port)):
                trying = port
                with self._servers_lock:
                    running = kind in self._servers
                if port != current or not running:
                    new[kind] = self._make_server(port)
        except OSError as e:
            for s in new.values():
                close_socket(s)
            return False, f"Port {trying} is not available: {e.strerror or e}"
        for kind, srv in new.items():
            self._install_server(kind, srv)
        self.chat_port, self.file_port = chat_port, file_port
        self._wake.set()
        return True, "Ports updated."

    def set_receive_dir(self, path: str):
        os.makedirs(path, exist_ok=True)
        self.receive_dir = path

    def _accept_loop(self, kind: str, srv: socket.socket, handler):
        while not self._stop.is_set():
            try:
                conn, addr = srv.accept()
            except OSError:
                with self._servers_lock:
                    current = self._servers.get(kind) is srv
                if not current or srv.fileno() == -1:
                    return
                time.sleep(self.cfg.network.accept_retry_delay)
                continue
            ip = addr[0]
            if not self.cfg.network.allow_public_ips and not is_lan_address(ip):
                close_socket(conn)  # Anvegis is a LAN tool: strangers from the internet get no answer
                continue
            if not self._hs_acquire(conn, ip):
                close_socket(conn)  # too many half-open handshakes (global or from this address)
                continue
            threading.Thread(target=handler, args=(conn, ip), daemon=True).start()
