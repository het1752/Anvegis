"""Pick the chats / groups a message is forwarded to."""

from __future__ import annotations

from PyQt5.QtCore import Qt
from anvegis.gui.widgets.common import PlainLabel
from PyQt5.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from anvegis.gui.icons import make_app_icon


class ForwardDialog(QDialog):
    """Tick one or more people / groups. ``targets`` = ``[("dm", name) | ("group", gid)]`` after OK."""

    def __init__(self, engine, entry: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Forward message")
        self.setWindowIcon(make_app_icon())
        self.resize(340, 460)
        self.targets: list = []
        is_file = entry.get("kind") == "file"
        lay = QVBoxLayout(self)
        preview = entry.get("text") or ""
        preview = ("File: " + preview) if is_file else preview.replace("\n", " ")
        lbl = PlainLabel("Forward:  " + (preview if len(preview) <= 70 else preview[:69] + "\u2026"))
        lbl.setObjectName("Muted")
        lbl.setWordWrap(True)
        lay.addWidget(lbl)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Search people and groups...")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        lay.addWidget(self.filter)
        self.list = QListWidget()
        lay.addWidget(self.list, 1)

        def header(text):
            it = QListWidgetItem(text)
            it.setFlags(Qt.NoItemFlags)
            self.list.addItem(it)

        people = sorted(engine.buddy_snapshot())
        if people:
            header("PEOPLE")
        for n in people:
            self._add("dm", n, engine.display_name(n), True)
        groups = engine.groups.list_all()
        if groups:
            header("GROUPS")
        for gid, g in sorted(groups.items(), key=lambda kv: kv[1]["name"].casefold()):
            self._add("group", gid, g["name"], True)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("Secondary")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("Forward")
        ok.setDefault(True)
        ok.clicked.connect(self._accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)

    def _add(self, kind: str, key: str, label: str, enabled: bool):
        it = QListWidgetItem(label)
        it.setData(Qt.UserRole, (kind, key))
        flags = Qt.ItemIsUserCheckable | Qt.ItemIsSelectable
        it.setFlags((flags | Qt.ItemIsEnabled) if enabled else Qt.NoItemFlags)
        it.setCheckState(Qt.Unchecked)
        self.list.addItem(it)

    def _apply_filter(self, text: str):
        q = text.strip().casefold()
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setHidden(bool(q) and it.data(Qt.UserRole) is not None and q not in it.text().casefold())

    def _accept(self):
        self.targets = [
            self.list.item(i).data(Qt.UserRole)
            for i in range(self.list.count())
            if self.list.item(i).data(Qt.UserRole) is not None and self.list.item(i).checkState() == Qt.Checked
        ]
        if not self.targets:
            QMessageBox.information(self, "Forward message", "Tick at least one person or group.")
            return
        self.accept()
