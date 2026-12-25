"""Small socket helpers."""

from __future__ import annotations

import socket
import sys
import threading


def close_socket(sock: socket.socket) -> None:
    """Close a socket so that threads blocked in accept()/recv() on it wake up.

    A plain ``close()`` does NOT interrupt a blocking ``accept``/``recv`` in another
    thread on Linux (the old listener / link would live on); ``shutdown()`` first does.
    """
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


def make_listener(host: str, port: int, backlog: int) -> socket.socket:
    """Create a bound, listening TCP socket (raises ``OSError`` if the port is taken)."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            # On Windows SO_REUSEADDR would let two programs silently bind the same
            # port. EXCLUSIVEADDRUSE gives a real "port in use".
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((host, port))
        srv.listen(backlog)
    except OSError:
        srv.close()
        raise
    return srv


class Deadline:
    """Closes ``sock`` if it is still open after ``seconds`` - a TOTAL time limit.

    ``socket.settimeout`` only limits each single recv(), so a peer that sends one byte every few seconds
    could keep a handshake thread alive forever. Use ``start()`` before the handshake and ``cancel()`` after.
    """

    def __init__(self, sock: socket.socket, seconds: float):
        self._timer = threading.Timer(seconds, close_socket, args=(sock,))
        self._timer.daemon = True

    def start(self) -> "Deadline":
        self._timer.start()
        return self

    def cancel(self) -> None:
        self._timer.cancel()
