"""Backup / restore dialogs (used by Settings and by the welcome screen)."""

from __future__ import annotations

import os
import time

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from anvegis.gui.dialogs.common import hint
from anvegis.gui.icons import make_app_icon
from anvegis.storage import backup
from anvegis.storage.backup import MAX_PASSPHRASE, BackupError, passphrase_checks

_OK, _BAD = "\u2714", "\u2718"
_GREEN, _RED = "#3fa56c", "#d0524b"


class PassphraseDialog(QDialog):
    """Asks for a passphrase (twice when creating a backup)."""

    def __init__(self, parent, title: str, intro: str, confirm: bool):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowIcon(make_app_icon())
        self.setMinimumWidth(380)
        self.confirm = confirm
        self.passphrase = ""
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        lay.addWidget(hint(intro))
        self.edit = QLineEdit()
        self.edit.setEchoMode(QLineEdit.Password)
        self.edit.setPlaceholderText("Passphrase")
        if confirm:  # a NEW passphrase stops at 12 characters; restoring stays wide so older backups still open
            self.edit.setMaxLength(MAX_PASSPHRASE)
        lay.addWidget(self.edit)
        self.edit2 = QLineEdit()
        self.edit2.setEchoMode(QLineEdit.Password)
        self.edit2.setPlaceholderText("Repeat passphrase")
        self.edit2.setVisible(confirm)
        if confirm:
            self.edit2.setMaxLength(MAX_PASSPHRASE)
        lay.addWidget(self.edit2)
        if confirm:
            show = QCheckBox("Show the passphrase while typing")
            show.toggled.connect(self._toggle_show)
            lay.addWidget(show)
            self.rules = QLabel()
            self.rules.setTextFormat(Qt.RichText)
            lay.addWidget(self.rules)
            lay.addWidget(hint("If you forget it, the backup cannot be opened."))
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("Secondary")
        cancel.clicked.connect(self.reject)
        self.ok_btn = QPushButton("Continue")
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self._accept)
        row.addWidget(cancel)
        row.addWidget(self.ok_btn)
        lay.addLayout(row)
        self.edit.returnPressed.connect(self._accept)
        self.edit2.returnPressed.connect(self._accept)
        if confirm:
            self.edit.textChanged.connect(self._refresh)
            self.edit2.textChanged.connect(self._refresh)
            self._refresh()

    @staticmethod
    def _line(text: str, ok: bool) -> str:
        color = _GREEN if ok else _RED
        mark = _OK if ok else _BAD
        return f'<span style="color:{color};">{mark}</span> {text}'

    def _toggle_show(self, on: bool):
        mode = QLineEdit.Normal if on else QLineEdit.Password
        self.edit.setEchoMode(mode)
        self.edit2.setEchoMode(mode)

    def _refresh(self):
        p = self.edit.text()
        checks = passphrase_checks(p)
        match = bool(p) and p == self.edit2.text()
        lines = [self._line(rule, ok) for rule, ok in checks]
        lines.append(self._line("both passphrases match", match))
        self.rules.setText("<br>".join(lines))
        self.ok_btn.setEnabled(all(ok for _r, ok in checks) and match)

    def _accept(self):
        p = self.edit.text()
        if self.confirm:
            if not self.ok_btn.isEnabled():  # Enter pressed before every rule is met
                return
        elif not p:
            return
        self.passphrase = p
        self.accept()


def create_backup_flow(parent, engine) -> bool:
    """Ask for a passphrase + file, then write the encrypted backup. True on success."""
    dlg = PassphraseDialog(
        parent,
        "Create backup",
        "Your chats, groups, contacts and identity key are packed into ONE file, encrypted with this passphrase.",
        confirm=True,
    )
    if not dlg.exec_():
        return False
    default = os.path.join(
        os.path.expanduser("~"), f"anvegis-{engine.my_name}-{time.strftime('%Y%m%d')}{backup.BACKUP_EXT}"
    )
    path, _ = QFileDialog.getSaveFileName(parent, "Save backup", default, f"Anvegis backup (*{backup.BACKUP_EXT})")
    if not path:
        return False
    if not path.lower().endswith(backup.BACKUP_EXT):
        path += backup.BACKUP_EXT
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        engine.history.flush()  # make sure everything in memory is on disk first
        engine.flush_state()
        n = backup.create_backup(engine.my_name, path, dlg.passphrase)
    except (BackupError, OSError) as e:
        QApplication.restoreOverrideCursor()
        QMessageBox.warning(parent, "Create backup", f"The backup could not be created:\n{e}")
        return False
    QApplication.restoreOverrideCursor()
    QMessageBox.information(
        parent,
        "Backup saved",
        f"Saved {n} files to:\n{path}\n\nKeep the passphrase safe - without it the backup cannot be opened. "
        "(Received files are not included.)",
    )
    return True


def restore_backup_flow(parent, engine=None) -> str | None:
    """Pick a backup and restore it. Returns the account name, or None if cancelled / failed.

    With a running ``engine`` the restore is *staged* and applied the next time Anvegis starts
    (so the running app cannot overwrite it); without one it is applied immediately."""
    path, _ = QFileDialog.getOpenFileName(
        parent, "Choose a backup", os.path.expanduser("~"), f"Anvegis backup (*{backup.BACKUP_EXT});;All files (*)"
    )
    if not path:
        return None
    dlg = PassphraseDialog(
        parent, "Restore backup", "Enter the passphrase this backup was protected with.", confirm=False
    )
    if not dlg.exec_():
        return None
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        manifest, zip_bytes = backup.read_backup(path, dlg.passphrase)
    except BackupError as e:
        QApplication.restoreOverrideCursor()
        QMessageBox.warning(parent, "Restore backup", str(e))
        return None
    QApplication.restoreOverrideCursor()
    account = str(manifest.get("account", ""))
    when = time.strftime("%d %b %Y %H:%M", time.localtime(manifest.get("created", 0)))
    r = QMessageBox.question(
        parent,
        "Restore backup",
        f"Restore the backup of account '{account}' made on {when}?\n\n"
        f"This REPLACES the chats, groups and keys of '{account}' on this computer. "
        "A safety copy of what is there now is kept in the Backups folder.",
    )
    if r != QMessageBox.Yes:
        return None
    try:
        if engine is not None:
            backup.stage_restore(path, dlg.passphrase)
        else:
            backup.apply_restore_zip(zip_bytes)
    except (BackupError, OSError) as e:
        QMessageBox.warning(parent, "Restore backup", f"Could not restore:\n{e}")
        return None
    return account
