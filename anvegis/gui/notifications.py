"""Unread counters, mute / Do-not-disturb and desktop notifications of the main window.

A mixin of :class:`anvegis.gui.main_window.MainWindow`: it relies on state created in ``MainWindow.__init__``
(``_unread``, ``_mentions``, ``config``, ``engine``, ``tray`` ...).
"""

from __future__ import annotations

import time

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QMenu, QSystemTrayIcon

from anvegis.gui.icons import make_app_icon

DND_CHOICES = (("1 hour", 3600), ("8 hours", 8 * 3600), ("Until I turn it off", -1))


class NotificationMixin:
    # ------------------------------------------------------------------
    # unread + notifications
    # ------------------------------------------------------------------
    def _bump_unread(self, kind: str, key: str, mention: bool = False):
        self._unread[(kind, key)] = self._unread.get((kind, key), 0) + 1
        if mention:
            self._mentions.add(key)
        self._after_unread_change()

    def _sync_unread_with_history(self, kind: str, name: str):
        """Make the badge at least as large as the number of stored messages that are not read yet.

        The stored history is the source of truth: a batch of messages / files delivered at once (for
        example after the sender was offline) must all be counted, even if the live counter lagged.
        """
        if kind != "dm":
            return
        stored = len(self.engine._unread_ids(name, name))
        if stored > self._unread.get((kind, name), 0):
            self._unread[(kind, name)] = stored
            self._after_unread_change()

    def _unread_summary(self, kind: str, key: str, latest: str) -> str:
        """Notification text for a new message: the message itself, or "N new messages" when several
        are waiting (e.g. a batch of files that arrived after the sender came back online)."""
        count = self._unread.get((kind, key), 0)
        return latest if count <= 1 else f"{count} new messages"

    def _clear_unread(self, kind: str, key: str):
        if kind == "group":
            self._mentions.discard(key)
        if self._unread.pop((kind, key), None) is not None:
            self._after_unread_change()

    # ------------------------------------------------------------------
    # mute (per chat / group; saved in the preferences)
    # ------------------------------------------------------------------
    def is_muted(self, kind: str, key: str) -> bool:
        muted = self.config["muted"]
        until = muted.get(f"{kind}:{key}")
        if until is None:
            return False
        if until < 0 or until > time.time():
            return True
        muted.pop(f"{kind}:{key}", None)  # the mute has run out
        self.config.save()
        return False

    def set_mute(self, kind: str, key: str, seconds: int):
        """Mute for ``seconds`` (-1 = until turned back on, 0 = unmute)."""
        muted = self.config["muted"]
        if seconds == 0:
            muted.pop(f"{kind}:{key}", None)
        else:
            muted[f"{kind}:{key}"] = -1 if seconds < 0 else time.time() + seconds
        self.config.save()
        self._mute_changed()

    def _mute_changed(self):
        self._chats_sig = None
        self._groups_sig = None
        self.buddy_list._sig = None
        self._after_unread_change()
        for w in list(self.chat_windows.values()) + list(self.group_windows.values()):
            w.update_mute_icon()

    def _prune_expired_mutes(self):
        now = time.time()
        gone = [k for k, v in self.config["muted"].items() if 0 <= v <= now]
        if gone:
            for k in gone:
                self.config["muted"].pop(k, None)
            self.config.save()
            self._mute_changed()

    # ------------------------------------------------------------------
    # Do not disturb (everything silent for a while)
    # ------------------------------------------------------------------
    def is_dnd(self) -> bool:
        until = self.config["dnd_until"]
        if until == 0:
            return False
        if until < 0 or until > time.time():
            return True
        self.config["dnd_until"] = 0.0  # it has run out
        self.config.save()
        self._update_dnd_button()
        return False

    def set_dnd(self, seconds: int):
        """Silence every notification for ``seconds`` (-1 = until turned off, 0 = off)."""
        self.config["dnd_until"] = 0.0 if seconds == 0 else (-1.0 if seconds < 0 else time.time() + seconds)
        self.config.save()
        self._update_dnd_button()

    def _update_dnd_button(self):
        on = self.config["dnd_until"] != 0
        self.dnd_btn.set_icon_name("bell_off" if on else "bell")
        until = self.config["dnd_until"]
        self.dnd_btn.setToolTip(
            "Do not disturb is ON - click to change"
            + ("" if until < 0 or not on else f" (until {time.strftime('%H:%M', time.localtime(until))})")
            if on
            else "Do not disturb"
        )
        if self.tray:
            self.tray.setToolTip(f"Anvegis - {self.engine.my_name}" + ("  (Do not disturb)" if on else ""))

    def _dnd_menu(self):
        m = QMenu(self)
        actions = {}
        if self.is_dnd():
            actions[m.addAction("Turn off Do not disturb")] = 0
        else:
            for label, secs in DND_CHOICES:
                actions[m.addAction(f"Do not disturb: {label}")] = secs
        chosen = m.exec_(self.dnd_btn.mapToGlobal(self.dnd_btn.rect().bottomLeft()))
        if chosen in actions:
            self.set_dnd(actions[chosen])

    def _after_unread_change(self):
        self._schedule_buddy_refresh()
        self._chats_sig = None
        self._schedule_chats_refresh()  # Chats rows too - live, no need to switch tabs
        self.refresh_group_list()  # group rows + tab badges show the new count at once
        total = sum(c for (k, key), c in self._unread.items() if not self.is_muted(k, key))
        if self.tray:
            self.tray.setIcon(make_app_icon(64, total))
            self.tray.setToolTip(f"Anvegis - {self.engine.my_name}" + (f"  ({total} unread)" if total else ""))

    def _notify(self, title: str, message: str, target=None, force: bool = False):
        """Tray notification. A muted chat stays silent - except when you are @mentioned (``force``)."""
        if not self.config["notifications"] or not self.tray:
            return
        if self.is_dnd():  # Do not disturb silences everything
            return
        if target and not force and self.is_muted(target[0], target[1]):
            return
        self._last_notify_target = target
        if len(message) > 200:  # a notification is a glance: never hand the desktop a huge text
            message = message[:200] + "..."
        if self._locked:  # the app is locked: do not leak who wrote what
            title, message = "Anvegis", "New activity (unlock to see it)"
        self.tray.showMessage(title, message, QSystemTrayIcon.NoIcon, self._ui.notification_ms)

    def _on_notification_clicked(self):
        t = self._last_notify_target
        if not t:
            self._show_main()
        elif t[0] == "dm":
            self.open_chat_with(t[1])
        else:
            self.open_group_window(t[1], focus=True)

    def _focus_window(self, w):
        if self._locked:  # nothing may pop up while the lock screen is showing
            return
        w.show()
        if w.isMinimized():
            w.setWindowState((w.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        w.raise_()
        w.activateWindow()
