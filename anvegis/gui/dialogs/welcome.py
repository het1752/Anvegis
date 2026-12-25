"""First-run / start-up dialog asking for the display name."""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from anvegis.config.settings import get_settings
from anvegis.domain.names import name_problem
from anvegis.gui.dialogs.common import hint
from anvegis.gui.icons import make_app_icon, make_logo_pixmap, make_wordmark


class WelcomeDialog(QDialog):
    """First run: just asks for a display name. Ports/IP need no typing."""

    def __init__(self, parent=None, default_name: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Welcome to Anvegis")
        self.setWindowIcon(make_app_icon())
        # same window size as the main window (340 x 700), laid out top-to-bottom like it:
        # brand at the top, the form in the middle, the buttons at the bottom
        self.resize(340, 700)
        self.setMinimumSize(300, 520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 22)
        lay.setSpacing(8)
        lay.addStretch(2)
        logo = QLabel()
        logo.setPixmap(make_logo_pixmap(104))
        logo.setMinimumHeight(112)
        logo.setAlignment(Qt.AlignCenter)
        lay.addWidget(logo)
        wm = QLabel()
        wm.setPixmap(make_wordmark(40))
        wm.setMinimumHeight(46)
        wm.setAlignment(Qt.AlignCenter)
        lay.addWidget(wm)
        t = QLabel("Secure chat for your local network.")
        t.setObjectName("Title")
        t.setAlignment(Qt.AlignCenter)
        t.setWordWrap(True)
        lay.addWidget(t)
        lay.addSpacing(6)
        h = hint(
            "Serverless, post-quantum encrypted LAN chat.\n"
            "Pick the name your colleagues will see.\n"
            "(Running a 2nd copy on this PC? Use a different name.)"
        )
        h.setAlignment(Qt.AlignCenter)
        h.setWordWrap(True)
        lay.addWidget(h)
        lay.addSpacing(18)
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("Your name")
        self.name_input.setMaxLength(32)
        self.name_input.setText(default_name)
        self.name_input.selectAll()
        self.name_input.returnPressed.connect(self._accept)
        lay.addWidget(self.name_input)
        ip_hint = hint(
            f"Your IP address (something like 1.2.3.4) is detected automatically. Default ports: chat "
            f"{get_settings().network.chat_port}, files {get_settings().network.file_port} "
            f"(change anytime in Settings)."
        )
        ip_hint.setWordWrap(True)
        lay.addWidget(ip_hint)
        lay.addStretch(3)
        btn = QPushButton("Continue")
        btn.setDefault(True)
        btn.clicked.connect(self._accept)
        lay.addWidget(btn)
        restore = QPushButton("Restore from a backup...")
        restore.setObjectName("Secondary")
        restore.setToolTip("New computer? Bring your chats and keys back from an Anvegis backup file.")
        restore.clicked.connect(self._restore)
        lay.addWidget(restore)
        self.name = ""

    def _restore(self):
        from anvegis.gui.dialogs.backup_dialog import restore_backup_flow

        account = restore_backup_flow(self, None)
        if account:
            self.name_input.setText(account)
            QMessageBox.information(
                self,
                "Backup restored",
                f"Your chats and keys for '{account}' are back.\n\nPress \u201cContinue\u201d to open it.",
            )

    def _accept(self):
        n = self.name_input.text().strip()
        problem = name_problem(n, get_settings().limits.name_max)
        if problem:
            QMessageBox.information(self, "Name needed", problem)
            return
        self.name = n
        self.accept()
