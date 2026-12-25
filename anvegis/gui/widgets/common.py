"""Small shared widgets: status dot, unread pill, list row, clickable frames."""

from __future__ import annotations

from PyQt5.QtCore import QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from anvegis.gui import theme


class PlainLabel(QLabel):
    """A QLabel that NEVER interprets its text as HTML.

    A plain ``QLabel`` guesses (``Qt.AutoText``): text that starts with something tag-like
    is rendered as rich text.  Anything that came from the network (message text, reply
    quotes, names) must be shown literally, so those labels use this class.
    """

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self.setTextFormat(Qt.PlainText)
        self.setText(text)


def status_dot(color: str, size: int = 9) -> QLabel:
    d = QLabel()
    d.setFixedSize(size, size)
    d.setStyleSheet(f"background-color: {color}; border-radius: 0px;")
    return d


def unread_text(n: int) -> str:
    """The exact count up to 99, then "99+"."""
    return str(n) if n < 100 else "99+"


class UnreadBadge(QWidget):
    """Flat rectangular badge with the number of unread messages ("99+" above 99)."""

    PAD = 4  # room around the pill so the overshoot of the pop is not clipped

    def __init__(self, n: int, animate: bool = False, height: int = 20, muted: bool = False):
        super().__init__()
        self._muted = muted  # grey instead of the brand gradient (the chat is muted)
        self._text = unread_text(n)
        self._h = height
        self._font = QFont(self.font())
        self._font.setBold(True)
        self._font.setPixelSize(max(9, int(height * 0.55)))
        w = max(height, QFontMetrics(self._font).horizontalAdvance(self._text) + 12)
        self._w = w
        self.setFixedSize(w + 2 * self.PAD, height + 2 * self.PAD)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setToolTip(f"{n} unread message{'s' if n != 1 else ''}")
        self._scale = 1.0
        self._anim = None
        if animate:
            self.pop()

    def text(self) -> str:
        return self._text

    def pop(self):
        """(No animation any more: the badge simply appears.)"""
        self._scale = 1.0

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.translate(self.width() / 2, self.height() / 2)
        rect = QRectF(-self._w / 2, -self._h / 2, self._w, self._h)
        fill = QColor("#7a7b72") if self._muted else QColor(theme.COLORS["highlight"])
        p.setPen(Qt.NoPen)
        p.setBrush(fill)
        p.drawRect(rect)
        p.setPen(QColor("white"))
        p.setFont(self._font)
        p.drawText(rect, Qt.AlignCenter, self._text)


_seen_counts: dict = {}  # row key -> last unread count shown (so only an INCREASE animates)


def unread_for(key: str, n: int, muted: bool = False) -> UnreadBadge | None:
    """The badge for a list row, or None when nothing is unread. It pops only when the count
    went UP since the row was last drawn (redraws with the same count stay still)."""
    prev = _seen_counts.get(key, 0)
    if n <= 0:
        _seen_counts.pop(key, None)
        return None
    _seen_counts[key] = n
    return UnreadBadge(n, animate=n > prev, muted=muted)


def unread_pill(n: int) -> UnreadBadge:
    return UnreadBadge(n)


class NavButton(QToolButton):
    """Bottom-bar tab with a small unread badge on its corner."""

    def __init__(self):
        super().__init__()
        self._badge: UnreadBadge | None = None
        self._count = 0

    def set_unread(self, n: int):
        if n == self._count and (self._badge is not None) == (n > 0):
            return
        animate = n > self._count
        self._count = n
        if self._badge is not None:
            self._badge.hide()
            self._badge.deleteLater()
            self._badge = None
        if n > 0:
            self._badge = UnreadBadge(n, animate=animate, height=16)
            self._badge.setParent(self)
            self._place()
            self._badge.show()

    def _place(self):
        if self._badge is not None:
            # in the top-right corner of the tab, never cut off ("99+" is wider than "5")
            self._badge.move(max(0, self.width() - self._badge.width() - 2), 0)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place()


def list_row(widget_badge: QWidget, title: str, subtitle: str, unread: int) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(8, 6, 8, 6)
    lay.setSpacing(10)
    lay.addWidget(widget_badge)
    col = QVBoxLayout()
    col.setSpacing(1)
    t = PlainLabel(title)
    t.setStyleSheet("font-weight: bold;")
    col.addWidget(t)
    if subtitle:
        s = PlainLabel(subtitle)
        s.setObjectName("Muted")
        s.setStyleSheet("font-size: 8pt;")
        col.addWidget(s)
    lay.addLayout(col, 1)
    if unread:
        lay.addWidget(UnreadBadge(unread))
    w.setAttribute(Qt.WA_TransparentForMouseEvents, True)
    return w


class ClickableBadgeHolder(QWidget):
    """Wraps the own-profile badge so clicking it opens Settings."""

    def __init__(self, on_click):
        super().__init__()
        self._on_click = on_click
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self.setCursor(Qt.PointingHandCursor)

    def set_widget(self, w):
        while self._lay.count():
            it = self._lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._lay.addWidget(w)

    def mousePressEvent(self, e):
        self._on_click()


class CallbackFrame(QFrame):
    def __init__(self, on_click):
        super().__init__()
        self._on_click = on_click
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, e):
        self._on_click()


class ClickableFrame(QFrame):
    clicked = pyqtSignal()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(e)
