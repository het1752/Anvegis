"""
Crypto layer (handshake version 3):

  - ML-KEM-768 does the per-session key exchange (fresh keypair every time).
  - ML-DSA-65 authenticates BOTH sides. The signatures cover a hash of the
    WHOLE handshake transcript (listener's KEM key + both identity keys + the
    KEM ciphertext), not just one value, so the two halves cannot be spliced
    together from different sessions or different peers.
  - HKDF-SHA256 turns the raw ML-KEM shared secret into TWO independent
    AES-256 keys (connector->listener and listener->connector), salted with
    the transcript hash. The raw KEM output is never used as a key directly.
  - AES-256-GCM encrypts every message/file frame under those keys. The 12-byte nonce is
    4 zero bytes + an 8-byte per-direction frame COUNTER (0, 1, 2, ...). The receiver keeps a
    sliding replay window, so a recorded frame that is injected again (or an old one) is refused.

Handshake (all frames are ``uint32 length | JSON``; the first three are plaintext):

  1. listener  -> connector : kem_pub, sig(hello), identity_pub, ver
  2. connector -> listener  : ciphertext, sig(transcript), identity_pub, ver
  3. listener  -> connector : finish_sig(transcript)
  then both sides exchange their names encrypted (this doubles as key
  confirmation: if the derived keys differ, decryption fails and the link dies).
"""

import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import mlkem
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from anvegis.config.settings import get_settings
from anvegis.protocol import recv_frame, send_frame
from anvegis.protocol.messages import HANDSHAKE_VERSION, MSG_CHAIN_HOPS, MSG_CHAIN_REQ, MSG_TEXT

from .identity import verify_signature

NONCE_BYTES = 12  # AES-GCM nonce length

# Domain-separation labels: a signature made for one purpose can never be
# replayed as a signature for another.
_TRANSCRIPT_LABEL = b"ANVEGIS3 PQ handshake transcript"
_SIG_LISTENER_HELLO = b"ANVEGIS3 sig listener-hello\x00"
_SIG_CONNECTOR = b"ANVEGIS3 sig connector\x00"
_SIG_LISTENER_FINISH = b"ANVEGIS3 sig listener-finish\x00"
_INFO_C2L = b"ANVEGIS3 aes-256-gcm key connector->listener"
_INFO_L2C = b"ANVEGIS3 aes-256-gcm key listener->connector"


REPLAY_WINDOW = 256  # how far out of order a frame may arrive (TCP delivers in order; threads may swap sends)


class ReplayError(ValueError):
    """A frame was replayed, duplicated or is too old: the link is dropped."""


class KeyMismatchError(ValueError):
    """The peer's identity key differs from the one we trust for that name and
    no valid rotation (continuity) proof was supplied."""

    def __init__(self, message: str, their_pub: bytes):
        super().__init__(message)
        self.their_pub = their_pub


@dataclass
class HandshakeResult:
    cipher: "SessionCipher"
    their_identity_pub: bytes
    continuity: list | None  # rotation proofs the peer offered: [(old_pub, signature), ...] oldest first, if any
    transcript_hash: bytes
    can_sync_chain: bool = False  # the peer understands the on-demand rotation-chain exchange (sync_rotation_chain)


class SessionCipher:
    """Drop-in for ``AESGCM`` (same encrypt()/decrypt() signature) that owns two keys: encrypt() uses the
    SEND key, decrypt() the RECEIVE key, so a frame can never be reflected back to its sender.

    seal()/open() add replay protection: every frame carries a strictly increasing counter as its
    AES-GCM nonce (so a (key, nonce) pair is never reused), and open() refuses a counter it has
    already accepted or one that fell out of the replay window."""

    def __init__(self, send_key: bytes, recv_key: bytes):
        self._send = AESGCM(send_key)
        self._recv = AESGCM(recv_key)
        self._send_counter = 0
        self._send_lock = threading.Lock()
        self._recv_highest = -1
        self._recv_seen: set = set()
        self._recv_lock = threading.Lock()

    def encrypt(self, nonce: bytes, data: bytes, associated_data: bytes | None) -> bytes:
        return self._send.encrypt(nonce, data, associated_data)

    def decrypt(self, nonce: bytes, data: bytes, associated_data: bytes | None) -> bytes:
        return self._recv.decrypt(nonce, data, associated_data)

    def seal(self, plaintext: bytes) -> bytes:
        """nonce(12) | ciphertext+tag, where nonce = 4 zero bytes + 8-byte big-endian frame counter."""
        with self._send_lock:
            counter = self._send_counter
            self._send_counter += 1
        nonce = b"\x00\x00\x00\x00" + counter.to_bytes(8, "big")
        return nonce + self._send.encrypt(nonce, plaintext, None)

    def open(self, blob: bytes) -> bytes:
        if len(blob) < NONCE_BYTES + 16:
            raise ValueError("encrypted frame too short")
        nonce, ct = blob[:NONCE_BYTES], blob[NONCE_BYTES:]
        if nonce[:4] != b"\x00\x00\x00\x00":
            raise ValueError("malformed frame counter")
        plaintext = self._recv.decrypt(nonce, ct, None)  # authenticate FIRST: a forged frame never touches the window
        counter = int.from_bytes(nonce[4:], "big")
        with self._recv_lock:
            if counter in self._recv_seen:
                raise ReplayError(f"replayed frame (counter {counter} was already received)")
            if self._recv_highest - counter >= REPLAY_WINDOW:
                raise ReplayError(f"frame too old (counter {counter}, newest seen {self._recv_highest})")
            self._recv_seen.add(counter)
            if counter > self._recv_highest:
                self._recv_highest = counter
                floor = self._recv_highest - REPLAY_WINDOW
                self._recv_seen = {c for c in self._recv_seen if c > floor}
        return plaintext


def _b(x: bytes) -> str:
    return x.hex()


def _ub(x: str) -> bytes:
    return bytes.fromhex(x)


def _lp(x: bytes) -> bytes:
    """Length-prefix, so concatenated fields can never be re-split differently."""
    return len(x).to_bytes(4, "big") + x


def listener_hello_payload(kem_pub: bytes, listener_identity_pub: bytes) -> bytes:
    return _SIG_LISTENER_HELLO + _lp(kem_pub) + _lp(listener_identity_pub)


def transcript_hash(kem_pub: bytes, listener_id_pub: bytes, ciphertext: bytes, connector_id_pub: bytes) -> bytes:
    """SHA-256 over everything that defines this one session."""
    h = hashlib.sha256()
    h.update(_TRANSCRIPT_LABEL)
    for part in (kem_pub, listener_id_pub, ciphertext, connector_id_pub):
        h.update(_lp(part))
    return h.digest()


def derive_session_keys(shared_secret: bytes, th: bytes) -> tuple[bytes, bytes]:
    """HKDF-SHA256(secret, salt=transcript hash) -> (connector->listener key, listener->connector key)."""

    def one(info: bytes) -> bytes:
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=th, info=info).derive(shared_secret)

    return one(_INFO_C2L), one(_INFO_L2C)


def make_cipher(shared_secret: bytes, th: bytes, role: str) -> SessionCipher:
    c2l, l2c = derive_session_keys(shared_secret, th)
    if role == "connector":
        return SessionCipher(send_key=c2l, recv_key=l2c)
    if role == "listener":
        return SessionCipher(send_key=l2c, recv_key=c2l)
    raise ValueError("role must be 'connector' or 'listener'")


def _pre_auth_limit() -> int:
    """Largest frame accepted while the peer is not yet authenticated (a real handshake message is ~25 KB)."""
    return get_settings().network.handshake_max_frame_bytes


def _read_msg(conn) -> dict:
    try:
        msg = json.loads(recv_frame(conn, _pre_auth_limit()).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"Malformed handshake message: {e}") from None
    if not isinstance(msg, dict):
        raise ValueError("Malformed handshake message (not an object).")
    return msg


def _field(msg: dict, key: str) -> bytes:
    try:
        return _ub(msg[key])
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"Malformed handshake message (missing or invalid '{key}').") from None


def _require_version(msg: dict) -> None:
    if msg.get("ver") != HANDSHAKE_VERSION:
        raise ValueError(
            "Peer uses an incompatible handshake version "
            f"(got {msg.get('ver')!r}, need {HANDSHAKE_VERSION}) - ask them to update Anvegis."
        )


MAX_PREV_HOPS = 6  # earlier rotations accepted in one message (a sender offers fewer: see identity.MAX_CHAIN_SENT)


def as_hops(continuity) -> list:
    """Rotation proofs as ``[(old_pub, signature), ...]`` oldest first, from either form:
    that list, or the single ``(signature, old_pub)`` pair older code passed around."""
    if not continuity:
        return []
    if isinstance(continuity, tuple) and len(continuity) == 2 and all(isinstance(x, bytes) for x in continuity):
        sig, old = continuity
        return [(old, sig)]
    return [(o, s) for o, s in continuity]


def rotation_ancestors(their_pub: bytes, continuity) -> set:
    """Every earlier key that ``their_pub`` provably descends from.  Hop i is a signature by ``old_i`` over the
    next key (``old_i+1``, or ``their_pub`` for the last hop); only the unbroken run that ends in ``their_pub`` counts."""
    hops = as_hops(continuity)
    out: set = set()
    target = their_pub
    for old, sig in reversed(hops):
        if not verify_signature(old, sig, target):
            break
        out.add(old)
        target = old
    return out


def _continuity_of(msg: dict) -> list | None:
    """The rotation proofs in a handshake message: the earlier hops (``continuity_prev``), then the last one
    (``continuity_sig`` / ``continuity_old_pub``, which older versions send alone)."""
    hops: list = []
    prev = msg.get("continuity_prev")
    if isinstance(prev, list):
        for item in prev[-MAX_PREV_HOPS:]:
            try:
                hops.append((_ub(item[0]), _ub(item[1])))
            except (TypeError, ValueError, IndexError, KeyError):
                hops = []
                break
    sig, old = msg.get("continuity_sig"), msg.get("continuity_old_pub")
    if sig and old:
        try:
            hops.append((_ub(old), _ub(sig)))
        except ValueError:
            return None
    return hops or None


def _with_continuity(out_msg: dict, identity) -> dict:
    out_msg["cx"] = 1  # "I can send the rest of my rotation chain on request" (see sync_rotation_chain)
    chain = identity.continuity_chain()
    if chain:
        last_old, last_sig = chain[-1]
        out_msg["continuity_sig"] = _b(last_sig)  # the last hop keeps its old fields (older versions read these)
        out_msg["continuity_old_pub"] = _b(last_old)
        if len(chain) > 1:
            out_msg["continuity_prev"] = [[_b(o), _b(s)] for o, s in chain[:-1]]
    return out_msg


def signed_kex_as_listener(conn, identity, expected_identity_pub: bytes | None) -> HandshakeResult:
    """Listener side. Raises ValueError (KeyMismatchError for a changed identity)
    if anything about the peer fails to verify."""
    priv = mlkem.MLKEM768PrivateKey.generate()
    kem_pub = priv.public_key().public_bytes_raw()
    my_id = identity.public_key_bytes()

    msg1 = {
        "kem_pub": _b(kem_pub),
        "sig": _b(identity.sign(listener_hello_payload(kem_pub, my_id))),
        "identity_pub": _b(my_id),
        "ver": HANDSHAKE_VERSION,
    }
    send_frame(conn, json.dumps(_with_continuity(msg1, identity)).encode("utf-8"))

    msg2 = _read_msg(conn)
    _require_version(msg2)
    their_id = _field(msg2, "identity_pub")
    _verify_or_raise(their_id, expected_identity_pub, msg2)

    ciphertext = _field(msg2, "ciphertext")
    th = transcript_hash(kem_pub, my_id, ciphertext, their_id)
    if not verify_signature(their_id, _field(msg2, "sig"), _SIG_CONNECTOR + th):
        raise ValueError(
            "Signature over the handshake transcript did not verify - possible impersonation or tampering."
        )

    try:
        shared_secret = priv.decapsulate(ciphertext)
    except ValueError:
        raise ValueError("Invalid ML-KEM ciphertext.") from None

    finish = {"finish_sig": _b(identity.sign(_SIG_LISTENER_FINISH + th))}
    send_frame(conn, json.dumps(finish).encode("utf-8"))

    return HandshakeResult(make_cipher(shared_secret, th, "listener"), their_id, _continuity_of(msg2), th, msg2.get("cx") == 1)


def signed_kex_as_connector(conn, identity, expected_identity_pub: bytes | None) -> HandshakeResult:
    msg1 = _read_msg(conn)
    _require_version(msg1)
    their_id = _field(msg1, "identity_pub")
    # A peer that can serve its rotation chain on request may be a successor of the key I trust that proves
    # itself only AFTER the handshake (the chain can be any length): the engine then decides who it is.
    _verify_or_raise(their_id, expected_identity_pub, msg1, defer=msg1.get("cx") == 1)

    kem_pub = _field(msg1, "kem_pub")
    if not verify_signature(their_id, _field(msg1, "sig"), listener_hello_payload(kem_pub, their_id)):
        raise ValueError("Signature on the key exchange did not verify - possible impersonation.")

    try:
        pub = mlkem.MLKEM768PublicKey.from_public_bytes(kem_pub)
    except ValueError:
        raise ValueError("Invalid ML-KEM public key.") from None
    shared_secret, ciphertext = pub.encapsulate()

    my_id = identity.public_key_bytes()
    th = transcript_hash(kem_pub, their_id, ciphertext, my_id)
    msg2 = {
        "ciphertext": _b(ciphertext),
        "sig": _b(identity.sign(_SIG_CONNECTOR + th)),
        "identity_pub": _b(my_id),
        "ver": HANDSHAKE_VERSION,
    }
    send_frame(conn, json.dumps(_with_continuity(msg2, identity)).encode("utf-8"))

    fin = _read_msg(conn)
    if not verify_signature(their_id, _field(fin, "finish_sig"), _SIG_LISTENER_FINISH + th):
        raise ValueError("Listener's final signature over the transcript did not verify - possible tampering.")

    return HandshakeResult(make_cipher(shared_secret, th, "connector"), their_id, _continuity_of(msg1), th, msg1.get("cx") == 1)


def check_identity(their_identity_pub: bytes, expected_identity_pub: bytes | None, continuity) -> str:
    """Compare a peer's identity key with the one we trust.

    Returns "new" (nothing to compare against), "same" or "rotated" (the new key
    descends from the trusted old key through signed rotations). Raises KeyMismatchError otherwise."""
    if expected_identity_pub is None:
        return "new"
    if their_identity_pub == expected_identity_pub:
        return "same"
    if continuity and expected_identity_pub in rotation_ancestors(their_identity_pub, continuity):
        return "rotated"
    raise KeyMismatchError(
        "Identity key does not match what we previously trusted for this name, and no valid "
        "rotation signature was provided - refusing the connection (possible impersonation).",
        their_identity_pub,
    )


def _verify_or_raise(their_identity_pub: bytes, expected_identity_pub, in_msg, defer: bool = False) -> None:
    try:
        check_identity(their_identity_pub, expected_identity_pub, _continuity_of(in_msg))
    except KeyMismatchError:
        if not defer:
            raise


def encrypt_bytes(aes, msg_type: int, body: bytes) -> bytes:
    plaintext = bytes([msg_type]) + body
    if hasattr(aes, "seal"):  # a SessionCipher: counter nonce + replay protection
        return aes.seal(plaintext)
    nonce = os.urandom(NONCE_BYTES)  # plain AESGCM (kept for compatibility)
    return nonce + aes.encrypt(nonce, plaintext, None)


def decrypt_bytes(aes, blob: bytes):
    if hasattr(aes, "open"):
        plaintext = aes.open(blob)
    else:
        nonce, ct = blob[:NONCE_BYTES], blob[NONCE_BYTES:]
        plaintext = aes.decrypt(nonce, ct, None)
    return plaintext[0], plaintext[1:]


def encrypt_text(aes: AESGCM, text: str) -> bytes:
    return encrypt_bytes(aes, MSG_TEXT, text.encode("utf-8"))


def decrypt_text(aes: AESGCM, blob: bytes) -> str:
    _msg_type, body = decrypt_bytes(aes, blob)
    return body.decode("utf-8", errors="replace")


def name_handshake_listener(conn, aes: AESGCM, my_name: str) -> str:
    blob = recv_frame(conn, _pre_auth_limit())
    their_name = decrypt_text(aes, blob)
    send_frame(conn, encrypt_text(aes, my_name))
    return their_name


def name_handshake_connector(conn, aes: AESGCM, my_name: str) -> str:
    send_frame(conn, encrypt_text(aes, my_name))
    blob = recv_frame(conn, _pre_auth_limit())
    return decrypt_text(aes, blob)


# ---- the rotation chain of ANY length, on demand ---------------------------------------------------------
# A handshake message (plaintext, size-limited) carries only the newest few rotations.  Somebody who was away
# for more rotations than that asks for the rest once the channel is encrypted: it names the keys it trusts
# (short ids), the other side answers with the signed rotations from the NEWEST of them up to now, in batches,
# and the receiver checks every signature as it arrives (so memory stays constant however long the chain is).

CHAIN_BATCH = 16  # rotations per frame (~170 KB)
MAX_WANTED_KEYS = 64  # keys one request may name
_KEY_ID_BYTES = 8


def key_id(pub: bytes) -> str:
    """Short id of a public key (first 8 bytes of its SHA-256), used to name a key without sending it."""
    return hashlib.sha256(pub).digest()[:_KEY_ID_BYTES].hex()


def _send_enc(conn, aes, msg_type: int, body: dict) -> None:
    send_frame(conn, encrypt_bytes(aes, msg_type, json.dumps(body).encode("utf-8")))


def _recv_enc(conn, aes, expected_type: int) -> dict:
    msg_type, body = decrypt_bytes(aes, recv_frame(conn))
    if msg_type != expected_type:
        raise ValueError("unexpected frame during the rotation-chain exchange")
    try:
        msg = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError("malformed rotation-chain frame") from None
    if not isinstance(msg, dict):
        raise ValueError("malformed rotation-chain frame")
    return msg


def sync_rotation_chain(conn, aes, identity, their_pub: bytes, wanted, time_budget: float = 60.0) -> set:
    """Both ends call this right after the name exchange, if BOTH advertised ``cx`` (``HandshakeResult.can_sync_chain``).

    ``wanted`` = the keys I trust for the account this peer claims to be (empty if I already know who it is).
    Sends my request, answers the peer's, then receives the answer to mine.  Returns the subset of ``wanted``
    that ``their_pub`` provably descends from through an unbroken run of valid signatures (possibly empty).
    Raises ValueError / ConnectionError if the peer misbehaves."""
    wanted = list(wanted)[:MAX_WANTED_KEYS]
    by_id = {key_id(k): k for k in wanted}
    _send_enc(conn, aes, MSG_CHAIN_REQ, {"ids": list(by_id)})
    ask = _recv_enc(conn, aes, MSG_CHAIN_REQ).get("ids")
    ids = {i for i in ask[:MAX_WANTED_KEYS] if isinstance(i, str)} if isinstance(ask, list) else set()
    hops = identity.chain_from(ids, key_id) if ids else []
    if not hops:
        _send_enc(conn, aes, MSG_CHAIN_HOPS, {"hops": [], "more": False})
    for i in range(0, len(hops), CHAIN_BATCH):
        batch = hops[i : i + CHAIN_BATCH]
        _send_enc(
            conn,
            aes,
            MSG_CHAIN_HOPS,
            {"hops": [[_b(o), _b(s)] for o, s in batch], "more": i + CHAIN_BATCH < len(hops)},
        )
    proven: set = set()
    started = time.monotonic()
    pending = None  # the newest hop received but not yet checked (its signature covers the NEXT key)
    first = None
    while True:
        if time.monotonic() - started > time_budget:
            raise ValueError("rotation chain took too long")
        msg = _recv_enc(conn, aes, MSG_CHAIN_HOPS)
        batch = msg.get("hops")
        if not isinstance(batch, list) or len(batch) > CHAIN_BATCH:
            raise ValueError("malformed rotation-chain frame")
        try:
            parsed = [(_ub(h[0]), _ub(h[1])) for h in batch]
        except (TypeError, ValueError, IndexError):
            raise ValueError("malformed rotation-chain frame") from None
        for old, sig in parsed:
            if pending is None:
                first = old
            elif not verify_signature(pending[0], pending[1], old):
                return set()  # a broken link: nothing is proven
            pending = (old, sig)
            if old in by_id.values():
                proven.add(old)
        if msg.get("more") is not True:
            break
    if pending is None or first not in by_id.values() or not verify_signature(pending[0], pending[1], their_pub):
        return set()
    return proven
