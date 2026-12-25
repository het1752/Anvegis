"""Create-group / add-member dialog."""

from __future__ import annotations

from PyQt5.QtCore import Qt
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


class CreateGroupDialog(QDialog):
    def __init__(
        self,
        buddy_names: list,
        parent=None,
        title="Create Group",
        fixed_name: str = None,
        remove: bool = False,
        verb: str = None,
        existing_names: list = None,
    ):
        """``verb`` overrides the button / prompt wording (e.g. "Make admin")."""
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(320, 420)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Group name:"))
        self._existing = {" ".join(n.split()).casefold() for n in (existing_names or [])}
        self.name_input = QLineEdit(fixed_name or "")
        self.name_input.setMaxLength(48)
        if fixed_name:
            self.name_input.setEnabled(False)
        lay.addWidget(self.name_input)
        prompt = (
            f"{verb} - tick one or more:"
            if verb
            else ("Remove members (tick one or more):" if remove else "Add members (tick one or more):")
        )
        lay.addWidget(QLabel(prompt))
        self.list = QListWidget()
        for n in buddy_names:
            it = QListWidgetItem(n)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked)
            self.list.addItem(it)
        self.list.itemClicked.connect(self._toggle_item)
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("Secondary")
        cancel.clicked.connect(self.reject)
        ok = QPushButton(verb or ("Remove" if remove else ("Create" if not fixed_name else "Add")))
        ok.clicked.connect(self._accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)
        self.group_name = ""
        self.selected_members = []

    @staticmethod
    def _toggle_item(item):
        item.setCheckState(Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked)

    def _accept(self):
        name = self.name_input.text().strip()
        members = [
            self.list.item(i).text() for i in range(self.list.count()) if self.list.item(i).checkState() == Qt.Checked
        ]
        if not name:
            QMessageBox.information(self, "Create Group", "Give the group a name.")
            return
        if self.name_input.isEnabled() and " ".join(name.split()).casefold() in self._existing:
            QMessageBox.information(
                self, "Create Group", f"You already have a group called '{name}'.\nChoose a different name."
            )
            self.name_input.setFocus()
            self.name_input.selectAll()
            return
        if not members:
            QMessageBox.information(self, self.windowTitle(), "Tick at least one person.")
            return
        self.group_name, self.selected_members = name, members
        self.accept()
