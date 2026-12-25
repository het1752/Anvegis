"""Small emoji picker popup."""

from __future__ import annotations

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QFrame, QGridLayout, QToolButton

EMOJIS = [
    "😀",
    "😃",
    "😄",
    "😁",
    "😆",
    "😅",
    "😂",
    "🤣",
    "😊",
    "🙂",
    "😉",
    "😍",
    "😘",
    "😎",
    "🤩",
    "🥳",
    "🤔",
    "😐",
    "😴",
    "😢",
    "😭",
    "😡",
    "😱",
    "🤯",
    "🙄",
    "😬",
    "🤗",
    "🤝",
    "👍",
    "👎",
    "👏",
    "🙌",
    "🙏",
    "💪",
    "👋",
    "✌️",
    "👌",
    "👀",
    "🔥",
    "✨",
    "🎉",
    "❤️",
    "💔",
    "💯",
    "✅",
    "❌",
    "⚠️",
    "❓",
    "☕",
    "🍕",
    "🍔",
    "🍰",
    "🎂",
    "🎵",
    "💡",
    "📎",
    "📁",
    "📷",
    "💻",
    "📱",
    "🔒",
    "🔑",
    "🚀",
    "⏰",
]


class EmojiPopup(QFrame):
    chosen = pyqtSignal(str)

    def __init__(self, parent=None, columns: int = 8):
        super().__init__(parent, Qt.Popup)
        self.setObjectName("Panel")
        grid = QGridLayout(self)
        grid.setContentsMargins(6, 6, 6, 6)
        grid.setSpacing(2)
        for i, e in enumerate(EMOJIS):
            b = QToolButton()
            b.setText(e)
            b.setStyleSheet("QToolButton { font-size: 15pt; padding: 3px; }")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(self._on_button_clicked)
            grid.addWidget(b, i // columns, i % columns)

    def _on_button_clicked(self):
        self._pick(self.sender().text())

    def _pick(self, ch: str):
        self.chosen.emit(ch)
        self.close()
