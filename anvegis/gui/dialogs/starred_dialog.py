"""All starred ("kept") messages in one place; double-click one to jump to it."""

from __future__ import annotations

import time

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout

from anvegis.gui.icons import make_app_icon


class StarredDialog(QDialog):
    chosen = pyqtSignal(str, str, str)  # kind ("dm"/"group"), conversation, message id

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.setWindowTitle("Starred messages - Anvegis")
        self.setWindowIcon(make_app_icon())
        self.resize(420, 520)
        lay = QVBoxLayout(self)
        self.status = QLabel("")
        self.status.setObjectName("Hint")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.itemActivated.connect(self._open)
        self.list.itemDoubleClicked.connect(self._open)
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        un = QPushButton("Unstar selected")
        un.setObjectName("Secondary")
        un.clicked.connect(self._unstar)
        row.addWidget(un)
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.reload()

    def reload(self):
        self.list.clear()
        items = self.engine.starred_messages()
        for r in items:
            when = time.strftime("%d %b %Y  %H:%M", time.localtime(r["ts"]))
            who = "You" if r["sender"] == self.engine.my_name else self.engine.sender_label(r["sender"])
            text = ("File: " + r["text"]) if r["file"] else r["text"].replace("\n", " ")
            it = QListWidgetItem(f"{r['label']}  \u00b7  {when}\n{who}: {text[:120]}")
            it.setData(Qt.UserRole, (r["kind"], r["conv"], r["id"]))
            self.list.addItem(it)
        n = len(items)
        self.status.setText(
            "Star a message (right-click > Star message) to keep it here. Starred messages never disappear."
            if not n
            else f"{n} starred message{'s' if n != 1 else ''}"
        )

    def _open(self, item):
        kind, conv, mid = item.data(Qt.UserRole)
        self.chosen.emit(kind, conv, mid)
        self.accept()

    def _unstar(self):
        it = self.list.currentItem()
        if not it:
            return
        kind, conv, mid = it.data(Qt.UserRole)
        from anvegis.domain.ids import group_history_key

        self.engine.set_star(group_history_key(conv) if kind == "group" else conv, mid, False)
        self.reload()
