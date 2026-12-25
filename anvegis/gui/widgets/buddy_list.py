"""Contact list: gradient badge, name, live status line (typing... / status / last seen), unread pill."""

from __future__ import annotations

import html

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from anvegis.domain.status import status_label
from anvegis.gui import formatting, theme
from anvegis.gui.icons import icon_pixmap, make_badge, tick_pixmap
from anvegis.gui.widgets.common import PlainLabel, status_dot, unread_for


class BuddyRow(QWidget):
    """One contact, laid out like a chat / group row: photo, name, time of the last message, a preview
    of it (with ticks when it is mine), the unread badge, and underneath the status / last seen."""

    def __init__(
        self,
        name: str,
        info: dict,
        unread: int,
        typing: bool,
        full_name: str,
        muted: bool = False,
        last: dict = None,
        avatar: str = None,
        blocked: bool = False,
        draft: str = "",
    ):
        super().__init__()
        c = theme.COLORS
        online = info.get("online", False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 7, 8, 7)
        lay.setSpacing(10)
        lay.addWidget(make_badge(name, 42, avatar=avatar))

        col = QVBoxLayout()
        col.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(5)
        n = PlainLabel(full_name or name)
        n.setStyleSheet(f"font-weight: bold; color: {c['fg'] if online else c['muted_fg']};")
        top.addWidget(n)
        if muted:
            bell = QLabel()
            bell.setPixmap(icon_pixmap("bell_off", c["muted_fg"], 13))
            bell.setToolTip("Notifications muted")
            top.addWidget(bell)
        top.addStretch(1)
        if last:
            tm = QLabel(formatting.format_list_time(last["ts"]))
            tm.setStyleSheet(f"font-size: 8pt; color: {c['highlight'] if unread else c['muted_fg']};")
            top.addWidget(tm)
        col.addLayout(top)

        mid = QHBoxLayout()
        mid.setSpacing(4)
        if draft and not blocked:
            pv = QLabel(
                f"<span style='color:{c['danger']}'>Draft:</span> {html.escape(draft.replace(chr(10), ' ')[:60])}"
            )
            pv.setTextFormat(Qt.RichText)
            pv.setObjectName("Muted")
            pv.setStyleSheet("font-size: 8.5pt;")
        elif typing and online:
            pv = QLabel("typing\u2026")
            pv.setStyleSheet(f"font-size: 8.5pt; font-style: italic; color: {c['online']};")
        else:
            if last and last.get("state"):
                tk = QLabel()
                tk.setPixmap(tick_pixmap(last["state"], 14))
                mid.addWidget(tk)
            pv = PlainLabel(last["text"] if last else "No messages yet")
            pv.setObjectName("Muted")
            pv.setStyleSheet("font-size: 8.5pt;")
        pv.setSizePolicy(
            QSizePolicy.Ignored, QSizePolicy.Preferred
        )  # a long preview is cut off, it never widens the row
        mid.addWidget(pv, 1)
        badge = unread_for(f"contacts:{name}", unread, muted)
        if badge:
            mid.addWidget(badge)
        col.addLayout(mid)

        bot = QHBoxLayout()
        bot.setSpacing(5)
        bot.addWidget(status_dot(theme.status_color(info.get("status_emoji"), online)))
        label = (
            status_label(info.get("status_emoji"), info.get("status_text"))
            if online
            else formatting.format_last_seen(info.get("last_seen"))
        )
        st = QLabel("Blocked" if blocked else label)
        st.setStyleSheet(f"font-size: 7.5pt; color: {c['danger'] if blocked else c['muted_fg']};")
        bot.addWidget(st)
        bot.addStretch(1)
        col.addLayout(bot)
        lay.addLayout(col, 1)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)


class BuddyList(QListWidget):
    clicked_name = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._muted = frozenset()
        self._last, self._avatars = {}, {}
        self._blocked, self._drafts = frozenset(), {}
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setSelectionMode(QListWidget.SingleSelection)
        self.setFocusPolicy(Qt.NoFocus)
        self._buddies, self._unread, self._typing, self._names = [], {}, set(), {}
        self._filter = ""
        self._sig = None
        self.itemClicked.connect(self._on_click)
        theme.register(self)

    def _on_click(self, item):
        name = item.data(Qt.UserRole)
        if name:
            self.clicked_name.emit(name)
        self.clearSelection()

    def retheme(self):
        self._sig = None
        self._rebuild()

    def set_filter(self, text: str):
        self._filter = text.lower().strip()
        self._sig = None
        self._rebuild()

    def update_buddies(
        self,
        ordered: list,
        unread: dict,
        typing: set,
        names: dict,
        muted: set = frozenset(),
        last: dict = None,
        avatars: dict = None,
        blocked: set = frozenset(),
        drafts: dict = None,
    ):
        self._buddies, self._unread, self._typing, self._names, self._muted = ordered, unread, typing, names, muted
        self._last, self._avatars = last or {}, avatars or {}
        self._blocked, self._drafts = blocked, drafts or {}
        sig = (
            self._filter,
            tuple(
                (
                    n,
                    i.get("online"),
                    i.get("status_text"),
                    i.get("status_emoji"),
                    0 if i.get("online") else int(i.get("last_seen") or 0) // 60,
                    unread.get(n, 0),
                    n in typing,
                    names.get(n, ""),
                    n in muted,
                    (self._last.get(n) or {}).get("sig"),
                    hash(self._avatars.get(n) or ""),
                    n in blocked,
                    self._drafts.get(n, ""),
                )
                for n, i in ordered
            ),
        )
        if sig == self._sig:
            return
        self._sig = sig
        self._rebuild()

    def _rebuild(self):
        scroll = self.verticalScrollBar().value()
        self.clear()
        for name, info in self._buddies:
            full = self._names.get(name, "")
            if self._filter and self._filter not in name.lower() and self._filter not in full.lower():
                continue
            item = QListWidgetItem()
            item.setData(Qt.UserRole, name)
            row = BuddyRow(
                name,
                info,
                self._unread.get(name, 0),
                name in self._typing,
                full,
                name in self._muted,
                self._last.get(name),
                self._avatars.get(name),
                name in self._blocked,
                self._drafts.get(name, ""),
            )
            item.setSizeHint(row.sizeHint())
            self.addItem(item)
            self.setItemWidget(item, row)
        self.verticalScrollBar().setValue(scroll)
