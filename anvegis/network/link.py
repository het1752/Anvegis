"""A live, encrypted, persistent connection to one peer."""

from __future__ import annotations

import json
import socket
import threading
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from anvegis.protocol import send_frame
from anvegis.security.crypto import encrypt_bytes

from .sockets import close_socket


class Link:
    """One live, encrypted link to one peer (chat, receipts, presence ride on it)."""

    def __init__(self, name: str, conn: socket.socket, aes: AESGCM, outgoing: bool):
        self.name, self.conn, self.aes, self.outgoing = name, conn, aes, outgoing
        self.send_lock = threading.Lock()  # frames from different threads must not interleave
        self.last_rx = time.time()
        self.last_tx = time.time()
        self.sent_ids: set = set()  # message ids already written on THIS link
        self.group_sent: dict = {}  # group id -> version of the group update already sent on THIS link
        self.dead = False
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass

    def send(self, msg_type: int, body: bytes) -> None:
        blob = encrypt_bytes(self.aes, msg_type, body)
        with self.send_lock:
            send_frame(self.conn, blob)
        self.last_tx = time.time()

    def send_json(self, msg_type: int, obj: dict) -> None:
        self.send(msg_type, json.dumps(obj).encode("utf-8"))

    def close(self) -> None:
        self.dead = True
        close_socket(self.conn)
