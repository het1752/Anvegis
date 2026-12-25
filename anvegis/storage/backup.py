"""Backup & restore of one account: chat history, group list, contacts cache, identity key, trusted
contact keys, app-lock vault and preferences, packed into ONE file protected by a passphrase.

File format (``.anvegisbak``)::

    "ANVEGISBAK1" | log2(N) | r | p | salt(16) | nonce(12) | AES-256-GCM( zip )

The key is derived from the passphrase with scrypt; the header is authenticated too. A wrong
passphrase (or a damaged / tampered file) simply fails to decrypt - nothing is written.

Restoring while the app is running would be undone by the running engine (it flushes its
in-memory history on exit), so the Settings dialog *stages* the decrypted backup and the next
start-up applies it before anything is loaded (:func:`apply_pending_restore`).
"""

from __future__ import annotations

import io
import json
import logging
import os
import shutil
import time
import zipfile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from anvegis import __version__

from anvegis.security.vault import PIN_REQUIRE_SPECIAL

from .paths import ensure_private_dir, get_app_base_dir, safe_filename
from .sqlite_util import snapshot

log = logging.getLogger(__name__)

MAGIC = b"ANVEGISBAK1"
MANIFEST = "anvegis-backup.json"
SCRYPT_LOG2_N, SCRYPT_R, SCRYPT_P = 17, 8, 1  # 128 MB; older backups (2**15) carry their own cost in the header
SALT_BYTES, NONCE_BYTES = 16, 12
HEADER_BYTES = len(MAGIC) + 3 + SALT_BYTES + NONCE_BYTES
# A NEW backup passphrase follows the same rules as the app lock PIN, but 8 to 12 characters.
MIN_PASSPHRASE, MAX_PASSPHRASE = 8, 12
MAX_RESTORE_BYTES = 4 * 1024**3  # refuse absurdly large (zip-bomb) archives
BACKUP_EXT = ".anvegisbak"
_SUBDIRS = ("History", "Identity", "Groups", "Profiles", "Trust", "Vault")


class BackupError(Exception):
    """Raised with a message that is safe to show to the user."""


def passphrase_rules() -> list[str]:
    rules = [
        f"{MIN_PASSPHRASE} to {MAX_PASSPHRASE} characters",
        "at least 1 lowercase letter (a-z)",
        "at least 1 UPPERCASE letter (A-Z)",
        "at least 1 digit (0-9)",
    ]
    if PIN_REQUIRE_SPECIAL:
        rules.append("at least 1 special character (! @ # $ % ...)")
    return rules


def passphrase_checks(p: str) -> list[tuple]:
    """[(rule text, satisfied?)] - same rules as the app lock PIN, with 8 to 12 characters."""
    ok = [
        MIN_PASSPHRASE <= len(p) <= MAX_PASSPHRASE and not any(c.isspace() for c in p),
        any(c.islower() for c in p),
        any(c.isupper() for c in p),
        any(c.isdigit() for c in p),
    ]
    if PIN_REQUIRE_SPECIAL:
        ok.append(any(not c.isalnum() and not c.isspace() for c in p))
    return list(zip(passphrase_rules(), ok, strict=True))


def passphrase_problems(p: str) -> list[str]:
    return [rule for rule, good in passphrase_checks(p) if not good]


def _derive(passphrase: str, salt: bytes, log2n: int, r: int, p: int) -> bytes:
    return Scrypt(salt=salt, length=32, n=2**log2n, r=r, p=p).derive(passphrase.encode("utf-8"))


def _check_account(account: str) -> str:
    safe = safe_filename(account or "")
    if safe in ("", ".", ".."):
        raise BackupError("The backup does not name a valid account.")
    return safe


def _account_files(account: str):
    """(zip path, real path) of everything that belongs to ``account``."""
    base = get_app_base_dir()
    safe = _check_account(account)
    out = []
    for sub in _SUBDIRS:
        root = os.path.join(base, sub, safe)
        for dirpath, _dirs, files in os.walk(root):
            for fn in files:
                if fn.endswith((".tmp", ".migrated", "-wal", "-shm", "-journal")) or ".db.corrupt-" in fn:
                    continue  # (a database is packed through SQLite's backup API below; its side files are not)
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, base).replace(os.sep, "/")
                out.append((rel, full))
    cfg = os.path.join(base, "Config", f"{safe}.json")
    if os.path.exists(cfg):
        out.append((f"Config/{safe}.json", cfg))
    return out


def create_backup(account: str, dest_path: str, passphrase: str) -> int:
    """Write an encrypted backup of ``account`` to ``dest_path``. Returns the number of files packed.

    The caller should flush any in-memory history to disk first (``engine.history.flush()``)."""
    problems = passphrase_problems(passphrase)
    if problems:
        raise BackupError("The passphrase does not meet the rules: " + "; ".join(problems))
    files = _account_files(account)
    if not files:
        raise BackupError("There is nothing to back up yet.")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        manifest = {
            "format": 1,
            "account": account,
            "created": time.time(),
            "app_version": __version__,
            "files": len(files),
        }
        zf.writestr(MANIFEST, json.dumps(manifest))
        for rel, full in files:
            if full.endswith(".db"):
                zf.writestr(rel, snapshot(full))  # a consistent copy of the SQLite file, even while the app runs
            else:
                zf.write(full, rel)
    salt, nonce = os.urandom(SALT_BYTES), os.urandom(NONCE_BYTES)
    header = MAGIC + bytes([SCRYPT_LOG2_N, SCRYPT_R, SCRYPT_P]) + salt + nonce
    key = _derive(passphrase, salt, SCRYPT_LOG2_N, SCRYPT_R, SCRYPT_P)
    blob = header + AESGCM(key).encrypt(nonce, buf.getvalue(), header)
    tmp = dest_path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(blob)
    os.replace(tmp, dest_path)
    return len(files)


def read_backup(path: str, passphrase: str) -> tuple[dict, bytes]:
    """Decrypt and sanity-check a backup. Returns ``(manifest, zip_bytes)``."""
    try:
        with open(path, "rb") as f:
            blob = f.read()
    except OSError as e:
        raise BackupError(f"Cannot read the file: {e}") from e
    if len(blob) < HEADER_BYTES + 16 or not blob.startswith(MAGIC):
        raise BackupError("This is not an Anvegis backup file.")
    off = len(MAGIC)
    log2n, r, p = blob[off], blob[off + 1], blob[off + 2]
    if not (10 <= log2n <= SCRYPT_LOG2_N and r == SCRYPT_R and p == SCRYPT_P):
    	raise BackupError("The backup file is damaged.")
    salt = blob[off + 3 : off + 3 + SALT_BYTES]
    nonce = blob[off + 3 + SALT_BYTES : HEADER_BYTES]
    header = blob[:HEADER_BYTES]
    try:
        zip_bytes = AESGCM(_derive(passphrase, salt, log2n, r, p)).decrypt(nonce, blob[HEADER_BYTES:], header)
    except InvalidTag as e:
        raise BackupError("Wrong passphrase, or the backup file is damaged.") from e
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            manifest = json.loads(zf.read(MANIFEST).decode("utf-8"))
            if sum(i.file_size for i in zf.infolist()) > MAX_RESTORE_BYTES:
                raise BackupError("The backup is unreasonably large.")
    except BackupError:
        raise
    except Exception as e:
        raise BackupError("The backup file is damaged.") from e
    _check_account(str(manifest.get("account", "")))
    return manifest, zip_bytes


def _allowed(safe: str):
    return tuple(f"{sub}/{safe}/" for sub in _SUBDIRS) + (f"Config/{safe}.json",)


def _makedirs_private(path: str, stop_at: str) -> None:
    """Create ``path`` and every missing parent below ``stop_at`` with mode 0o700 (owner only)."""
    missing = []
    cur = path
    while cur and cur != stop_at and not os.path.isdir(cur):
        missing.append(cur)
        cur = os.path.dirname(cur)
    for d in reversed(missing):
        ensure_private_dir(d)


def _lock_down_tree(root: str) -> None:
    """Owner-only permissions (dirs 0o700, files 0o600) for everything below ``root``; a no-op on Windows."""
    if not os.path.exists(root):
        return
    try:
        os.chmod(root, 0o700)
        for dirpath, dirnames, filenames in os.walk(root):
            for d in dirnames:
                os.chmod(os.path.join(dirpath, d), 0o700)
            for f in filenames:
                os.chmod(os.path.join(dirpath, f), 0o600)
    except OSError:
        log.warning("could not tighten permissions of %s", root, exc_info=True)


def purge_plain_keys_in_safety_copies(account: str = "") -> None:
    """App lock was switched on: also wipe the PLAIN key files that restore safety copies still hold, so turning
    the lock on really leaves no readable private key behind. (The chats in those copies need the wiped history
    key and can no longer be opened - the safety copies are for a failed restore, not long-term archives.)"""
    from anvegis.security.vault import shred_file

    root = os.path.join(get_app_base_dir(), "Backups")
    try:
        copies = [os.path.join(root, d) for d in os.listdir(root) if d.startswith("pre-restore-")]
    except OSError:
        return
    for copy in copies:
        for rel in (("Identity", "identity.key"), ("History", "_local.key")):
            path = os.path.join(copy, *rel)
            if os.path.isfile(path):
                try:
                    shred_file(path)
                except OSError:
                    log.warning("could not wipe %s", path, exc_info=True)


def apply_restore_zip(zip_bytes: bytes) -> str:
    """Put a decrypted backup in place. The account's current data is first moved to
    ``<data>/Backups/pre-restore-<time>/`` so nothing is ever lost. Returns the account name."""
    base = get_app_base_dir()
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        account = str(json.loads(zf.read(MANIFEST).decode("utf-8")).get("account", ""))
        safe = _check_account(account)
        prefixes = _allowed(safe)
        members = []
        for info in zf.infolist():
            name = info.filename
            parts = name.split("/")
            if info.is_dir() or name == MANIFEST:
                continue
            if name.startswith("/") or ".." in parts or "\\" in name or not name.startswith(prefixes):
                raise BackupError(f"Refusing to restore an unexpected path: {name!r}")
            members.append(info)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backups_root = os.path.join(base, "Backups")
        ensure_private_dir(backups_root)
        safety = os.path.join(backups_root, f"pre-restore-{stamp}")
        for sub in _SUBDIRS:  # keep what is there now, then clear it so no stale files linger
            src = os.path.join(base, sub, safe)
            if os.path.isdir(src):
                shutil.copytree(src, os.path.join(safety, sub))
                shutil.rmtree(src)
        cfg = os.path.join(base, "Config", f"{safe}.json")
        if os.path.exists(cfg):
            os.makedirs(os.path.join(safety, "Config"), exist_ok=True)
            shutil.copy2(cfg, os.path.join(safety, "Config", f"{safe}.json"))
        _lock_down_tree(safety)  # the safety copy holds the old plain keys: owner only
        for info in members:
            target = os.path.join(base, *info.filename.split("/"))
            _makedirs_private(os.path.dirname(target), base)
            # owner-only from the first byte (keys and chats must never be world-readable, whatever the umask)
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
            with zf.open(info) as src_f, os.fdopen(fd, "wb") as out:
                shutil.copyfileobj(src_f, out)
    return account


def restore_backup(path: str, passphrase: str) -> str:
    """Decrypt ``path`` and apply it right now (only when no engine is running)."""
    _manifest, zip_bytes = read_backup(path, passphrase)
    return apply_restore_zip(zip_bytes)


# ---- staged restore (used by Settings while the app is running) ----------------------------
def _pending_path() -> str:
    return os.path.join(get_app_base_dir(), "Restore", "pending.zip")


def stage_restore(path: str, passphrase: str) -> str:
    """Verify the passphrase now, remember the backup, apply it on the next start. Returns the account."""
    manifest, zip_bytes = read_backup(path, passphrase)
    dest = _pending_path()
    ensure_private_dir(os.path.dirname(dest))
    # the staged zip is DECRYPTED (it holds the plain keys): owner-only, and wiped again once applied
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(zip_bytes)
    return str(manifest["account"])


def apply_pending_restore() -> str | None:
    """Called once at start-up, before anything is loaded. Returns the restored account name, if any."""
    p = _pending_path()
    if not os.path.exists(p):
        return None
    try:
        with open(p, "rb") as f:
            account = apply_restore_zip(f.read())
        log.info("restored backup for account %r", account)
        return account
    except Exception:
        log.exception("could not apply the pending restore")
        return None
    finally:
        from anvegis.security.vault import shred_file

        try:
            shred_file(p)  # overwrite, then delete: it held the decrypted keys
        except OSError:
            try:
                os.remove(p)
            except OSError:
                pass
