"""Filesystem layout. Everything lives under one root (``ANVEGIS_DATA_DIR`` or the default).

<root>/History/<account>/      history.db (SQLite: one encrypted row per message) + local key; *.dat.migrated = old per-chat files
<root>/Identity/<account>/     ML-DSA identity key
<root>/Groups/<account>/       groups.json
<root>/Profiles/<account>/     peers.db (SQLite: profiles + last seen + last known address; peers.json = old format, imported once)
<root>/Trust/<account>/        trust.db (SQLite: pinned peer identity keys + verified marks; trust.json = old format, imported once)
<root>/Vault/<account>/        vault.json (OPTIONAL app lock: keys encrypted under your PIN)
<root>/Voice/                  voice messages you recorded
<root>/Config/                 per-account preferences
<root>/Received Files/         default download folder
"""

from __future__ import annotations

import hashlib
import os
import sys

from anvegis.config.settings import get_settings
from anvegis.domain.filenames import is_windows_reserved

APP_FOLDER_NAME = "Anvegis"


def get_app_base_dir() -> str:
    """Root data folder: ``ANVEGIS_DATA_DIR`` if set, else ``~/Anvegis`` (``Documents\\Anvegis`` on Windows)."""
    custom = get_settings().storage.data_dir
    if custom:
        return os.path.abspath(os.path.expanduser(custom))
    home = os.path.expanduser("~")
    if sys.platform.startswith("win"):
        return os.path.join(home, "Documents", APP_FOLDER_NAME)
    return os.path.join(home, APP_FOLDER_NAME)


def safe_filename(name: str) -> str:
    """Reduce an arbitrary name to something safe to use as a file/folder name."""
    keep = "-_.() "
    return "".join(c for c in name if c.isalnum() or c in keep) or "unknown"


def unique_filename(name: str) -> str:
    """A file name for something keyed by a NAME FROM THE NETWORK (a contact's chat history), such that two
    different names never share a file.

    :func:`safe_filename` drops characters, so "Alice!" and "Alice" would both become "Alice" and one person
    could overwrite the other's history. An ordinary name keeps its plain file name (existing files stay where
    they are); a name that had to be changed gets ``~`` and 8 hex digits of its hash added (``~`` is removed by
    :func:`safe_filename`, so such a name can never equal a plain one)."""
    cleaned = safe_filename(name)
    if (
        cleaned == name
        and name not in (".", "..")
        and not name.endswith((" ", "."))
        and not is_windows_reserved(name.split(".")[0])
    ):
        return name
    digest = hashlib.sha256(name.encode("utf-8", "surrogatepass")).hexdigest()[:8]
    return f"{cleaned[:48].rstrip(' .')}~{digest}"


def _ensure(path: str) -> str:
    os.makedirs(path, exist_ok=True)
    return path


def ensure_private_dir(path: str) -> str:
    """Create a folder that only the current user may enter (0o700; a no-op on Windows)."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def write_private(path: str, data: bytes) -> None:
    """Atomically write ``data`` to ``path`` so that only the current user can read it.

    The temp file is created with mode 0o600 *before* any byte is written (no window where the secret is
    world-readable), flushed and fsync'ed, then renamed over the target. Used for every key and vault file.
    """
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    os.replace(tmp, path)


def get_receive_dir() -> str:
    return _ensure(os.path.join(get_app_base_dir(), "Received Files"))


def get_history_dir(my_name: str) -> str:
    return ensure_private_dir(os.path.join(get_app_base_dir(), "History", safe_filename(my_name)))


def get_identity_dir(my_name: str) -> str:
    return ensure_private_dir(os.path.join(get_app_base_dir(), "Identity", safe_filename(my_name)))


def get_groups_path(my_name: str) -> str:
    return os.path.join(_ensure(os.path.join(get_app_base_dir(), "Groups", safe_filename(my_name))), "groups.json")


def get_peers_path(my_name: str) -> str:
    return os.path.join(get_app_base_dir(), "Profiles", safe_filename(my_name), "peers.json")


def get_trust_path(my_name: str) -> str:
    return os.path.join(get_app_base_dir(), "Trust", safe_filename(my_name), "trust.json")


def get_vault_path(my_name: str) -> str:
    return os.path.join(get_app_base_dir(), "Vault", safe_filename(my_name), "vault.json")


def get_voice_dir() -> str:
    return _ensure(os.path.join(get_app_base_dir(), "Voice"))


def get_config_dir() -> str:
    return _ensure(os.path.join(get_app_base_dir(), "Config"))
