"""Length-prefixed TCP framing: ``uint32 big-endian length | payload``."""

from __future__ import annotations

import socket
import struct

from anvegis.config.settings import get_settings

_LENGTH = struct.Struct(">I")


def send_frame(sock: socket.socket, data: bytes) -> None:
    sock.sendall(_LENGTH.pack(len(data)) + data)


def recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("peer disconnected")
        buf += chunk
    return bytes(buf)


def recv_frame(sock: socket.socket, max_frame: int | None = None) -> bytes:
    """Read one frame; refuses frames larger than ``max_frame`` (default: settings)."""
    limit = max_frame if max_frame is not None else get_settings().network.max_frame_bytes
    (length,) = _LENGTH.unpack(recv_exact(sock, _LENGTH.size))
    if length > limit:
        raise ConnectionError("oversized frame")
    return recv_exact(sock, length)
