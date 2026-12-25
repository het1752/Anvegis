"""Per-conversation settings that both sides share: today only "disappearing messages".

``{conversation key: {"ttl": seconds (0 = off), "ts": time of the change}}``. The newest change wins
everywhere (a stale frame never undoes a newer choice). Kept next to the history files (so it is
in a backup too) in the clear - it holds no message content."""

from __future__ import annotations

import json
import logging
import os
import threading
import time

from .paths import get_history_dir

log = logging.getLogger(__name__)

DISAPPEAR_CHOICES = (0, 3600, 24 * 3600, 7 * 24 * 3600)  # off, 1 hour, 1 day, 7 days


def ttl_label(ttl: int) -> str:
    return {0: "off", 3600: "1 hour", 24 * 3600: "1 day", 7 * 24 * 3600: "7 days"}.get(ttl, f"{ttl} s")


class ChatSettingsStore:
    def __init__(self, my_name: str):
        self.path = os.path.join(get_history_dir(my_name), "_chat_settings.json")
        self._lock = threading.Lock()
        self.data: dict = {}
        try:
            with open(self.path) as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                self.data = loaded
        except (OSError, ValueError):
            pass

    def _save(self):
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(self.data, f)
            os.replace(tmp, self.path)
        except OSError:
            log.exception("could not save %s", self.path)

    def get(self, key: str) -> dict:
        with self._lock:
            return dict(self.data.get(key) or {"ttl": 0, "ts": 0.0})

    def ttl(self, key: str) -> int:
        with self._lock:
            return int((self.data.get(key) or {}).get("ttl", 0))

    def merge(self, key: str, ttl: int, ts: float) -> bool:
        """Adopt (``ttl``, ``ts``) if it is newer than what we have. True if the timer value changed."""
        with self._lock:
            cur = self.data.get(key) or {"ttl": 0, "ts": 0.0}
            if ts <= cur["ts"]:
                return False
            changed = int(cur["ttl"]) != int(ttl)
            self.data[key] = {"ttl": int(ttl), "ts": float(ts)}
            self._save()
            return changed

    def set(self, key: str, ttl: int) -> bool:
        with self._lock:
            cur = self.data.get(key) or {"ttl": 0, "ts": 0.0}
            if int(cur["ttl"]) == int(ttl):
                return False
            self.data[key] = {"ttl": int(ttl), "ts": max(time.time(), cur["ts"] + 0.001)}
            self._save()
            return True
