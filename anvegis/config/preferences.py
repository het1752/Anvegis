"""Per-account user preferences, saved as JSON (survive restarts).

    <data dir>/Config/<account>.json   preferences of one account
    <data dir>/Config/app.json         remembers the last account name used

Not to be confused with :mod:`anvegis.config.settings` (deployment configuration read from the
environment). Preferences are what the *user* changes in the Settings dialog; their initial
values come from the settings (``ANVEGIS_CHAT_PORT``, ``ANVEGIS_THEME`` ...).
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from anvegis.storage.paths import get_config_dir, safe_filename

from .settings import Settings, get_settings

log = logging.getLogger(__name__)


def default_preferences(settings: Settings | None = None) -> dict:
    """Initial preference values for a new account."""
    s = settings or get_settings()
    return {
        "chat_port": s.network.chat_port,
        "file_port": s.network.file_port,
        "theme": s.ui.theme,  # "dark" | "light"
        "notifications": s.ui.notifications,
        "minimize_to_tray": s.ui.minimize_to_tray,
        "receive_dir": "",  # "" = default <data dir>/Received Files
        "auto_accept_files": True,  # True = accept incoming files automatically (default); False = ask before saving each one
        "scan_subnets": s.network.probe_enabled,  # search the networks below for people behind routers (default OFF)
        "reach_networks": [],  # networks / addresses the USER added: [{"net": "10.20.3.0/24", "pref": false}], private only
        "max_file_gb": s.transfer.max_file_gb,  # largest single file I accept (default ANVEGIS_FILE_MAX_SIZE_GB)
        "full_name": "",  # profile (shared with people you chat with)
        "dob": "",  # ISO date "YYYY-MM-DD" or ""
        "bio": "",  # max ANVEGIS_BIO_MAX characters
        "avatar": "",  # profile photo: base64 JPEG (see gui/avatars.py), "" = initials
        "blocked": [],  # people I blocked
        "drafts": {},  # "dm:<name>" / "group:<id>" -> unsent text of that chat
        "dnd_until": 0.0,  # Do not disturb: 0 = off, -1 = until turned off, else the unix time it ends
        "chat_style": {},  # "dm:<name>" / "group:<id>" -> {"accent": preset, "bg": preset, "bg_path": file}
        "muted": {},  # "dm:<name>" / "group:<id>" -> unix time the mute ends (-1 = until turned back on)
    }


def _atomic_write(path: str, data: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def load_last_name() -> str | None:
    try:
        with open(os.path.join(get_config_dir(), "app.json"), encoding="utf-8") as f:
            return json.load(f).get("last_name") or None
    except (OSError, ValueError):
        return None


def save_last_name(name: str) -> None:
    try:
        _atomic_write(os.path.join(get_config_dir(), "app.json"), {"last_name": name})
    except OSError:
        log.warning("could not remember the last account name", exc_info=True)


class Preferences:
    """Dict-like preferences of one account (``prefs["theme"]``); call :meth:`save` to persist."""

    def __init__(self, name: str, settings: Settings | None = None):
        self.path = os.path.join(get_config_dir(), f"{safe_filename(name)}.json")
        self.data = default_preferences(settings)
        try:
            with open(self.path, encoding="utf-8") as f:
                stored = json.load(f)
            if "reach_networks" not in stored and stored.get("scan_extra_ranges"):
   
                from anvegis.network.netutil import normalize_reach_entries

                entries, _p = normalize_reach_entries([t for t in str(stored["scan_extra_ranges"]).replace(";", ",").replace(" ", ",").split(",") if t])
                stored["reach_networks"] = entries
                stored["scan_subnets"] = False
            if "reach_networks" in stored:  # never trust the file: keep only valid private entries
                from anvegis.network.netutil import normalize_reach_entries

                stored["reach_networks"] = normalize_reach_entries(stored["reach_networks"])[0]
            self.data.update({k: v for k, v in stored.items() if k in self.data})
        except (OSError, ValueError):
            pass

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.data[key] = value

    def save(self) -> None:
        try:
            _atomic_write(self.path, self.data)
        except OSError:
            log.warning("could not save preferences to %s", self.path, exc_info=True)
