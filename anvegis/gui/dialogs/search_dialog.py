"""Search every chat and group at once; double-click a hit to jump to that message."""

from __future__ import annotations

import time

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import QDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

from anvegis.gui.icons import make_app_icon

DEBOUNCE_MS = 250
SNIPPET_CONTEXT = 45  # characters shown on each side of the match


def snippet(text: str, query: str) -> str:
    flat = text.replace("\n", " ")
    i = flat.casefold().find(query.casefold().strip())
    if i < 0:
        return flat[: 2 * SNIPPET_CONTEXT]
    a, b = max(0, i - SNIPPET_CONTEXT), min(len(flat), i + len(query.strip()) + SNIPPET_CONTEXT)
    return ("\u2026" if a else "") + flat[a:b] + ("\u2026" if b < len(flat) else "")


class SearchDialog(QDialog):
    chosen = pyqtSignal(str, str, str)  # kind ("dm"/"group"), conversation (name / group id), message id

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.setWindowTitle("Search messages - Anvegis")
        self.setWindowIcon(make_app_icon())
        self.resize(480, 520)
        lay = QVBoxLayout(self)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Search all chats and groups (at least 2 letters)...")
        self.edit.setClearButtonEnabled(True)
        self.edit.textChanged.connect(self._schedule)
        lay.addWidget(self.edit)
        self.status = QLabel("")
        self.status.setObjectName("Hint")
        lay.addWidget(self.status)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.itemActivated.connect(self._open)
        self.list.itemDoubleClicked.connect(self._open)
        lay.addWidget(self.list, 1)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._search)
        self.edit.setFocus()

    def _schedule(self, _t=""):
        self._timer.start(DEBOUNCE_MS)

    def _search(self):
        q = self.edit.text()
        self.list.clear()
        if len(q.strip()) < 2:
            self.status.setText("")
            return
        results = self.engine.search_history(q)
        for r in results:
            when = time.strftime("%d %b %Y  %H:%M", time.localtime(r["ts"]))
            who = "You" if r["sender"] == self.engine.my_name else self.engine.sender_label(r["sender"])
            it = QListWidgetItem(f"{r['label']}  \u00b7  {when}\n{who}: {snippet(r['text'], q)}")
            it.setData(Qt.UserRole, (r["kind"], r["conv"], r["id"]))
            self.list.addItem(it)
        n = len(results)
        self.status.setText(f"{n} match{'es' if n != 1 else ''}" if n else "No matches")

    def _open(self, item):
        kind, conv, mid = item.data(Qt.UserRole)
        self.chosen.emit(kind, conv, mid)
        self.accept()
