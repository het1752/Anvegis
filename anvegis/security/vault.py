"""Optional per-account APP LOCK ("vault").

What it protects
    The two secrets that everything else depends on:
      * the ML-DSA-65 identity key  (proves who you are)
      * the history key             (decrypts your chat history on disk)
    Without app lock these sit in plain files next to the data. With app lock they are
    ENCRYPTED under a key derived from your PIN, and the plain files are wiped.

Where the PIN is stored
    NOWHERE. Not the PIN, not a hash of it. Only this file is written:

        <data dir>/Vault/<account>/vault.json
            { "v": 1, "n": 16, "r": 8, "p": 1,
              "salt":  random 16 bytes,
              "nonce": random 12 bytes,
              "blob":  AES-256-GCM( key = scrypt(PIN, salt), data = {identity seed, history key} ) }

    To check a PIN the app derives the key with scrypt and tries to decrypt the blob. A wrong PIN
    makes the GCM authentication fail, so the vault doubles as the PIN check and nothing about the
    PIN can be read from disk. scrypt is deliberately slow and memory-hard (about a quarter of a
    second and 64 MB per guess), which makes offline guessing expensive.

Per user
    One vault per account name (``Vault/<account>/``): every account has its own PIN, or none.

Limits you should know about
    * Forgot the PIN = the encrypted history and identity key cannot be recovered. That is the point.
      (Make a backup from Settings first if you want a safety net.)
    * A short PIN is only as strong as the PIN you choose; pick something random.
    * While the app is running the secrets are in memory (as in every app).
    * Contact names, profiles and settings files are not encrypted; the chat history and the key are.
"""

from __future__ import annotations

import json
import logging
import os
import threading

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from anvegis.storage.paths import ensure_private_dir, get_vault_path, write_private

log = logging.getLogger(__name__)

# ---- PIN rules (change here, the dialogs and the tests follow) ----------------------------
PIN_MIN, PIN_MAX = 8, 15  # a NEW PIN must have 8 to 15 characters (no fewer, no more)
PIN_UNLOCK_MAX = 64  # the unlock box stays wide so a PIN made under the older 8-64 rule can still open its vault
PIN_REQUIRE_SPECIAL = True  # set False to require only lowercase + uppercase + digit

SCRYPT_LOG2_N, SCRYPT_R, SCRYPT_P = 17, 8, 1  # 128 MB; vaults made earlier (2**16) keep their own cost
_MIN_LOG2_N, _MAX_LOG2_N = 14, 20  # refuse a tampered file that tries to make us use silly parameters
SALT_BYTES, NONCE_BYTES = 16, 12
VERSION = 1

SECRET_IDENTITY = "identity_seed"
SECRET_HISTORY = "history_key"


class VaultError(Exception):
    """Raised with a message that is safe to show to the user."""


def pin_rules() -> list[str]:
    rules = [
        f"{PIN_MIN} to {PIN_MAX} characters",
        "at least 1 lowercase letter (a-z)",
        "at least 1 UPPERCASE letter (A-Z)",
        "at least 1 digit (0-9)",
    ]
    if PIN_REQUIRE_SPECIAL:
        rules.append("at least 1 special character (! @ # $ % ...)")
    return rules


def pin_checks(pin: str) -> list[tuple]:
    """[(rule text, satisfied?)] in the same order as :func:`pin_rules` (used for the live checklist)."""
    ok = [
        PIN_MIN <= len(pin) <= PIN_MAX and not any(c.isspace() for c in pin),
        any(c.islower() for c in pin),
        any(c.isupper() for c in pin),
        any(c.isdigit() for c in pin),
    ]
    if PIN_REQUIRE_SPECIAL:
        ok.append(any(not c.isalnum() and not c.isspace() for c in pin))
    return list(zip(pin_rules(), ok, strict=True))


def pin_problems(pin: str) -> list[str]:
    """The rules that are NOT met (empty list = the PIN is acceptable)."""
    return [rule for rule, good in pin_checks(pin) if not good]


def shred_file(path: str) -> None:
    """Overwrite a file with zeros, then delete it (best effort: SSD wear-levelling may keep old blocks)."""
    try:
        size = os.path.getsize(path)
        with open(path, "r+b") as f:
            f.write(b"\x00" * size)
            f.flush()
            os.fsync(f.fileno())
    except OSError:
        pass
    try:
        os.remove(path)
    except OSError:
        pass


def _derive(pin: str, salt: bytes, log2n: int, r: int, p: int) -> bytes:
    return Scrypt(salt=salt, length=32, n=2**log2n, r=r, p=p).derive(pin.encode("utf-8"))


def _aad(log2n: int, r: int, p: int, salt: bytes) -> bytes:
    return b"ANVEGISVAULT" + bytes([VERSION, log2n, r, p]) + salt  # parameters are authenticated too


class Vault:
    """One account's app lock. ``enabled`` = a vault file exists. ``unlocked`` = the PIN was entered
    this run (secrets and the derived key are then held in memory only)."""

    def __init__(self, account: str, path: str | None = None):
        self.account = account
        self.path = path or get_vault_path(account)
        self._lock = threading.Lock()
        self._kek: bytes | None = None
        self._params = (SCRYPT_LOG2_N, SCRYPT_R, SCRYPT_P)
        self._salt: bytes | None = None
        self._secrets: dict[str, bytes] | None = None

    # ---- state ---------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return os.path.isfile(self.path)

    @property
    def unlocked(self) -> bool:
        return self._secrets is not None

    # ---- file helpers --------------------------------------------------
    def _read_file(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            salt, nonce, blob = bytes.fromhex(d["salt"]), bytes.fromhex(d["nonce"]), bytes.fromhex(d["blob"])
            n, r, p = int(d["n"]), int(d["r"]), int(d["p"])
            if d.get("v") != VERSION or len(salt) != SALT_BYTES or len(nonce) != NONCE_BYTES:
                raise ValueError("unsupported vault format")
            if not (_MIN_LOG2_N <= n <= _MAX_LOG2_N) or r != SCRYPT_R or p != SCRYPT_P:
                raise ValueError("vault parameters out of range")
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise VaultError(f"The app-lock file is damaged or unreadable ({e}).") from None
        return {"salt": salt, "nonce": nonce, "blob": blob, "n": n, "r": r, "p": p}

    def _write_file(self, secrets: dict[str, bytes], kek: bytes, salt: bytes, params: tuple) -> None:
        n, r, p = params
        nonce = os.urandom(NONCE_BYTES)
        plain = json.dumps({k: v.hex() for k, v in secrets.items()}).encode()
        blob = AESGCM(kek).encrypt(nonce, plain, _aad(n, r, p, salt))
        doc = {"v": VERSION, "n": n, "r": r, "p": p, "salt": salt.hex(), "nonce": nonce.hex(), "blob": blob.hex()}
        ensure_private_dir(os.path.dirname(self.path))
        write_private(self.path, json.dumps(doc).encode("utf-8"))

    def _try_open(self, pin: str):
        """(secrets, kek, salt, params) if the PIN is right, else None. Never changes any state."""
        d = self._read_file()
        kek = _derive(pin, d["salt"], d["n"], d["r"], d["p"])
        try:
            plain = AESGCM(kek).decrypt(d["nonce"], d["blob"], _aad(d["n"], d["r"], d["p"], d["salt"]))
            secrets = {k: bytes.fromhex(v) for k, v in json.loads(plain).items()}
        except (InvalidTag, ValueError):
            return None
        return secrets, kek, d["salt"], (d["n"], d["r"], d["p"])

    # ---- operations ----------------------------------------------------
    def check_pin(self, pin: str) -> bool:
        """Is this the right PIN? (used by the 'Lock now' screen; does not change anything)"""
        return self._try_open(pin) is not None

    def unlock(self, pin: str) -> bool:
        """Open the vault. False = wrong PIN. Raises VaultError if the file is damaged."""
        opened = self._try_open(pin)
        if opened is None:
            return False
        with self._lock:
            self._secrets, self._kek, self._salt, self._params = opened
        return True

    def get(self, name: str) -> bytes | None:
        if self._secrets is None:
            raise VaultError("The app lock is not unlocked.")
        return self._secrets.get(name)

    def set(self, name: str, value: bytes) -> None:
        """Replace one secret (e.g. after an automatic identity-key rotation) and re-encrypt the vault."""
        with self._lock:
            if self._secrets is None or self._kek is None:
                raise VaultError("The app lock is not unlocked.")
            self._secrets[name] = value
            self._write_file(self._secrets, self._kek, self._salt, self._params)

    def enable(self, pin: str, secrets: dict[str, bytes]) -> None:
        """Create the vault from the current plain secrets. The caller wipes the plain key files afterwards."""
        problems = pin_problems(pin)
        if problems:
            raise VaultError("The PIN does not meet the rules: " + "; ".join(problems))
        salt = os.urandom(SALT_BYTES)
        params = (SCRYPT_LOG2_N, SCRYPT_R, SCRYPT_P)
        kek = _derive(pin, salt, *params)
        with self._lock:
            self._write_file(secrets, kek, salt, params)
            self._secrets, self._kek, self._salt, self._params = dict(secrets), kek, salt, params

    def change_pin(self, old_pin: str, new_pin: str) -> None:
        opened = self._try_open(old_pin)
        if opened is None:
            raise VaultError("The current PIN is wrong.")
        problems = pin_problems(new_pin)
        if problems:
            raise VaultError("The new PIN does not meet the rules: " + "; ".join(problems))
        secrets = opened[0]
        salt = os.urandom(SALT_BYTES)  # fresh salt for the new PIN
        params = (SCRYPT_LOG2_N, SCRYPT_R, SCRYPT_P)
        kek = _derive(new_pin, salt, *params)
        with self._lock:
            self._write_file(secrets, kek, salt, params)
            self._secrets, self._kek, self._salt, self._params = secrets, kek, salt, params

    def read_for_disable(self, pin: str) -> dict[str, bytes]:
        """Verify the PIN and return the secrets so the caller can write them back as plain files."""
        opened = self._try_open(pin)
        if opened is None:
            raise VaultError("The PIN is wrong.")
        return opened[0]

    def remove(self) -> None:
        """Delete the vault file (call only after the plain key files were written back)."""
        with self._lock:
            shred_file(self.path)
            self._secrets = self._kek = self._salt = None
