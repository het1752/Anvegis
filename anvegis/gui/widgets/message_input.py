"""Message box: Enter sends, Shift+Enter inserts a line break, grows up to ~7 lines, then scrolls."""

from __future__ import annotations

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QImage
from PyQt5.QtWidgets import QPlainTextEdit


class MessageInput(QPlainTextEdit):
    """Enter = send, Shift+Enter = new line. Grows up to ~4 lines."""

    submit = pyqtSignal()
    image_pasted = pyqtSignal(QImage)  # Ctrl+V with a picture on the clipboard (e.g. a screenshot)
    files_pasted = pyqtSignal(list)  # Ctrl+V after copying files in the file manager

    def __init__(self, parent=None):
        super().__init__(parent)
        self.key_hook = None  # optional callable(QKeyEvent) -> bool; True = the key was handled (mention popup)
        self.max_chars = 65536  # set from the engine's limit by the chat window; text beyond it is cut off (paste too)
        self._trimming = False
        self.textChanged.connect(self._enforce_limit)
        self.setObjectName("MsgInput")
        self.setPlaceholderText("Type a message...")
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)  # always visible so the user can scroll long text
        # documentSizeChanged fires after word-wrap layout, so wrapped lines are counted correctly.
        self.document().documentLayout().documentSizeChanged.connect(self._fit)
        self._fit()

    def _enforce_limit(self):
        if self._trimming or len(self.toPlainText()) <= self.max_chars:
            return
        self._trimming = True
        try:
            cur = self.textCursor()
            cur.setPosition(self.max_chars)
            cur.movePosition(cur.End, cur.KeepAnchor)
            cur.removeSelectedText()  # drop what does not fit, keeping the undo history
        finally:
            self._trimming = False

    _MIN_HEIGHT = 64  # roomy default: about two lines of text
    _MAX_HEIGHT = 180  # grows up to ~7 lines, then the scrollbar takes over
    _CHROME_PX = 24  # stylesheet padding (6 + 6), frame and document margins

    def _fit(self, *_):
        """Resize the box to its wrapped content, clamped between the minimum and maximum height.

        For a QPlainTextEdit the document layout reports its size in *lines*, so the value is converted to
        pixels with the font's line spacing.
        """
        lines = max(1.0, self.document().size().height())
        h = int(lines * self.fontMetrics().lineSpacing()) + self._CHROME_PX
        self.setFixedHeight(max(self._MIN_HEIGHT, min(h, self._MAX_HEIGHT)))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()  # a width change re-wraps the text, which changes the line count

    def canInsertFromMimeData(self, source):
        return source.hasImage() or source.hasUrls() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        urls = source.urls() if source.hasUrls() else []
        files = [u.toLocalFile() for u in urls if u.isLocalFile()]
        if files and len(files) == len(urls):  # copied files -> send them, don't paste their paths
            self.files_pasted.emit(files)
            return
        if source.hasImage() and not source.hasText():  # a screenshot / copied picture
            img = QImage(source.imageData())
            if not img.isNull():
                self.image_pasted.emit(img)
                return
        super().insertFromMimeData(source)

    def keyPressEvent(self, e):
        if self.key_hook is not None and self.key_hook(e):
            return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not (e.modifiers() & Qt.ShiftModifier):
            self.submit.emit()
            return
        super().keyPressEvent(e)
