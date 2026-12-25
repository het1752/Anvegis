"""App-lock dialogs: the unlock screen and the 'set / change PIN' form with a live rule checklist."""

from __future__ import annotations

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from anvegis.gui import theme
from anvegis.gui.icons import icon_pixmap, make_app_icon
from anvegis.security.vault import PIN_MAX, PIN_UNLOCK_MAX, VaultError, pin_checks

MAX_ATTEMPTS = 5
_OK, _BAD = "\u2714", "\u2718"  # (no backslashes inside f-string expressions: Python < 3.12 forbids them)
_GREEN, _RED = "#3fa56c", "#d0524b"


def _pin_edit(placeholder: str, existing: bool = False) -> QLineEdit:
    """A PIN box. A NEW PIN stops at PIN_MAX characters (nothing more can be typed); a box that checks an
    EXISTING PIN stays wide, so a PIN made under the older longer rule can still unlock."""
    e = QLineEdit()
    e.setEchoMode(QLineEdit.Password)
    e.setPlaceholderText(placeholder)
    e.setMaxLength(PIN_UNLOCK_MAX if existing else PIN_MAX)
    return e


class UnlockDialog(QDialog):
    """Asks for the PIN.

    mode="startup": unlocks the vault (the engine cannot start without it).
    mode="lock":    the 'Lock now' screen; the vault is already open, the PIN is only re-checked.
    mode="verify":  asks for the PIN before a sensitive action (turning app lock off). ``self.pin`` holds it.
    """

    def __init__(self, vault, account: str, mode: str = "startup", title: str = "", parent=None):
        super().__init__(parent)
        self.vault, self.mode = vault, mode
        self.pin: str | None = None
        self._attempts = 0
        self.setWindowTitle(title or f"Anvegis is locked - {account}")
        self.setWindowIcon(make_app_icon())
        self.setModal(True)
        self.setMinimumWidth(360)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 18)
        lay.setSpacing(10)
        ic = QLabel()
        ic.setPixmap(icon_pixmap("lock", theme.COLORS["accent"], 40))
        ic.setAlignment(Qt.AlignCenter)
        lay.addWidget(ic)
        head = QLabel(f"<b>{account}</b>" if mode != "verify" else "<b>Enter your PIN</b>")
        head.setAlignment(Qt.AlignCenter)
        lay.addWidget(head)
        sub = QLabel(
            "Enter your PIN to open Anvegis." if mode != "verify" else "Your PIN is needed to confirm this change."
        )
        sub.setObjectName("Hint")
        sub.setAlignment(Qt.AlignCenter)
        lay.addWidget(sub)
        self.edit = _pin_edit("PIN", existing=True)
        self.edit.returnPressed.connect(self._try)
        lay.addWidget(self.edit)
        self.err = QLabel("")
        self.err.setStyleSheet(f"color: {theme.COLORS['danger']};")
        self.err.setAlignment(Qt.AlignCenter)
        self.err.setWordWrap(True)
        lay.addWidget(self.err)
        row = QHBoxLayout()
        self.quit_btn = QPushButton("Cancel" if mode == "verify" else "Quit Anvegis")
        self.quit_btn.setObjectName("Secondary")
        self.quit_btn.clicked.connect(self.reject)
        self.quit_btn.setAutoDefault(False)  # Enter must never trigger Quit / Cancel
        self.quit_btn.setDefault(False)
        self.ok_btn = QPushButton("Unlock" if mode != "verify" else "Confirm")
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self._try)
        row.addWidget(self.quit_btn)
        row.addWidget(self.ok_btn)
        lay.addLayout(row)
        self._left = 0
        self._wrong_msg = ""
        self._wait = QTimer(self)
        self._wait.setInterval(1000)
        self._wait.timeout.connect(self._tick)

    def _check(self, pin: str) -> bool:
        if self.mode == "startup":
            return self.vault.unlock(pin)
        return self.vault.check_pin(pin)

    def _try(self):
        if not self.ok_btn.isEnabled() or self.edit.isReadOnly():  # still counting down
            return
        pin = self.edit.text()
        QApplication.setOverrideCursor(Qt.WaitCursor)  # scrypt is slow on purpose (about a quarter of a second)
        try:
            ok = self._check(pin)
        except VaultError as e:
            QApplication.restoreOverrideCursor()
            self.err.setText(str(e))
            return
        finally:
            if QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()
        if ok:
            self.pin = pin
            self.accept()
            return
        self._attempts += 1
        self.edit.clear()
        if self._attempts >= MAX_ATTEMPTS:
            self.err.setText("Too many wrong attempts.")
            self.reject()
            return
        self._left = min(2 * self._attempts, 10)  # a short, growing pause after every wrong PIN
        self._wrong_msg = f"Wrong PIN ({self._attempts}/{MAX_ATTEMPTS})."
        self.err.setText(f"{self._wrong_msg} Try again in {self._left} s.")
        self.ok_btn.setEnabled(False)
        self.edit.setReadOnly(True)  # keep focus in the PIN box (a disabled box would push focus onto Quit)
        self.edit.setFocus()
        self._wait.start()

    def _tick(self):
        self._left -= 1
        if self._left > 0:
            self.err.setText(f"{self._wrong_msg} Try again in {self._left} s.")
            return
        self._wait.stop()
        self.err.setText(f"{self._wrong_msg} Enter your PIN again.")
        self._unfreeze()

    def _unfreeze(self):
        self.ok_btn.setEnabled(True)
        self.edit.setReadOnly(False)
        self.edit.setFocus()


class SetPinDialog(QDialog):
    """Choose a PIN (and, when changing it, give the current one). OK stays disabled until every rule is met."""

    def __init__(self, ask_old: bool = False, title: str = "Set app lock PIN", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowIcon(make_app_icon())
        self.setModal(True)
        self.setMinimumWidth(380)
        self.old_pin = ""
        self.new_pin = ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(8)
        self.old = None
        if ask_old:
            self.old = _pin_edit("Current PIN", existing=True)
            lay.addWidget(self.old)
        self.new = _pin_edit("New PIN")
        self.new.textChanged.connect(self._refresh)
        lay.addWidget(self.new)
        self.confirm = _pin_edit("Repeat the new PIN")
        self.confirm.textChanged.connect(self._refresh)
        lay.addWidget(self.confirm)
        show = QCheckBox("Show the PIN while typing")
        show.toggled.connect(self._toggle_show)
        lay.addWidget(show)
        self.rules = QLabel()
        self.rules.setTextFormat(Qt.RichText)
        lay.addWidget(self.rules)
        row = QHBoxLayout()
        cancel = QPushButton("Cancel")
        cancel.setObjectName("Secondary")
        cancel.clicked.connect(self.reject)
        self.ok_btn = QPushButton("Save PIN")
        self.ok_btn.setDefault(True)
        self.ok_btn.clicked.connect(self._accept)
        row.addWidget(cancel)
        row.addWidget(self.ok_btn)
        lay.addLayout(row)
        self._refresh()

    @staticmethod
    def _line(text: str, ok: bool) -> str:
        color = _GREEN if ok else _RED
        mark = _OK if ok else _BAD
        return f'<span style="color:{color};">{mark}</span> {text}'

    def _toggle_show(self, on: bool):
        mode = QLineEdit.Normal if on else QLineEdit.Password
        for e in (self.old, self.new, self.confirm):
            if e is not None:
                e.setEchoMode(mode)

    def _refresh(self):
        pin = self.new.text()
        checks = pin_checks(pin)
        match = bool(pin) and pin == self.confirm.text()
        lines = [self._line(rule, ok) for rule, ok in checks]
        lines.append(self._line("both PINs match", match))
        self.rules.setText("<br>".join(lines))
        self.ok_btn.setEnabled(all(ok for _r, ok in checks) and match)

    def _accept(self):
        self.old_pin = self.old.text() if self.old is not None else ""
        self.new_pin = self.new.text()
        self.accept()
