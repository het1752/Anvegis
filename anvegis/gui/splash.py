"""Start-up screen: logo, name, what Anvegis is, three plain facts and a thin progress bar.

Same size as the main window. How long it stays is ``ANVEGIS_SPLASH_SECONDS`` (``.env``); ``0`` skips it.
Click or press any key to skip.
"""

from __future__ import annotations

import time

from PyQt5.QtCore import QEventLoop, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PyQt5.QtWidgets import QApplication, QWidget

from anvegis import APP_NAME, AUTHOR, __version__
from anvegis.gui import theme
from anvegis.gui.constants import MAIN_WINDOW_HEIGHT, MAIN_WINDOW_WIDTH
from anvegis.gui.icons import make_app_icon

W, H = MAIN_WINDOW_WIDTH, MAIN_WINDOW_HEIGHT  # same size as the main window
_MARGIN = 32
_LOGO = 88  # px
_FACTS = (
    "No server and no account. It works on your own network, even without internet.",
    "Messages and files are encrypted from your computer to theirs.",
    "Every file is checked piece by piece, so a damaged copy is noticed.",
)


class SplashScreen(QWidget):
    def __init__(self, seconds: float):
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setFixedSize(W, H)
        self.setWindowTitle(APP_NAME)
        self.setCursor(Qt.PointingHandCursor)
        self._seconds = max(0.5, float(seconds))
        self._t0 = time.monotonic()
        self._loop = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def run(self):
        """Show the screen and block (running Qt's event loop) until it is over."""
        scr = QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()
        if scr:
            g = scr.availableGeometry()
            self.move(g.center().x() - W // 2, g.center().y() - H // 2)
        self.show()
        self.raise_()
        self.activateWindow()
        self._t0 = time.monotonic()
        self._loop = QEventLoop()
        self._timer.start(40)
        self._loop.exec_()
        self._timer.stop()
        self.close()

    def finish(self):
        if self._loop is not None and self._loop.isRunning():
            self._loop.quit()

    def _tick(self):
        if time.monotonic() - self._t0 >= self._seconds:
            self.finish()
            return
        self.update()

    def mousePressEvent(self, e):
        self.finish()

    def keyPressEvent(self, e):
        self.finish()

    def paintEvent(self, _e):
        c = theme.COLORS
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor(c["panel_bg"]))
        p.setPen(QPen(QColor(c["border"]), 1))
        p.drawRect(0, 0, W - 1, H - 1)
        inner_w = W - 2 * _MARGIN

        # logo, name and one-line description, centred
        p.drawPixmap(int((W - _LOGO) / 2), 96, make_app_icon(_LOGO * 2).pixmap(QSize(_LOGO, _LOGO)))
        title = QFont()
        title.setFamilies(["Trebuchet MS", "Tahoma", "DejaVu Sans"])
        title.setPixelSize(34)
        title.setBold(True)
        p.setFont(title)
        p.setPen(QColor(c["fg"]))
        p.drawText(QRectF(0, 200, W, 48), Qt.AlignCenter, APP_NAME)

        body = QFont()
        body.setFamilies(["Tahoma", "Verdana", "DejaVu Sans"])
        body.setPixelSize(13)
        p.setFont(body)
        p.setPen(QColor(c["muted_fg"]))
        p.drawText(QRectF(0, 248, W, 22), Qt.AlignCenter, "Private chat for your local network")

        # divider
        p.setPen(QPen(QColor(c["border"]), 1))
        p.drawLine(_MARGIN, 300, W - _MARGIN, 300)

        # three plain facts, each with a small square marker
        y = 326
        for fact in _FACTS:
            p.fillRect(QRectF(_MARGIN, y + 5, 6, 6), QColor(c["accent"]))
            rect = QRectF(_MARGIN + 18, y, inner_w - 18, 52)
            p.setPen(QColor(c["fg"]))
            p.setFont(body)
            p.drawText(rect, Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, fact)
            y += 62

        mono = QFont()
        mono.setFamilies(["Consolas", "Lucida Console", "DejaVu Sans Mono"])
        mono.setPixelSize(11)
        p.setFont(mono)
        p.setPen(QColor(c["muted_fg"]))
        p.drawText(QRectF(_MARGIN, y + 6, inner_w, 18), Qt.AlignLeft | Qt.AlignVCenter, "ML-KEM-768 / ML-DSA-65 / AES-256-GCM")

        # bottom: version and author, progress bar, skip hint
        small = QFont(body)
        small.setPixelSize(12)
        p.setFont(small)
        p.drawText(QRectF(_MARGIN, H - 78, inner_w, 16), Qt.AlignLeft | Qt.AlignVCenter, f"Version {__version__}  \u00b7  {AUTHOR}")
        frac = min(1.0, (time.monotonic() - self._t0) / self._seconds)
        bar = QRectF(_MARGIN, H - 52, inner_w, 4)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["panel_bg_alt"]))
        p.drawRect(bar)
        p.setBrush(QColor(c["accent"]))
        p.drawRect(QRectF(bar.x(), bar.y(), bar.width() * frac, bar.height()))
        p.setPen(QColor(c["muted_fg"]))
        p.drawText(QRectF(_MARGIN, H - 40, inner_w, 16), Qt.AlignLeft | Qt.AlignVCenter, "Click to skip")


def show_splash(settings=None) -> None:
    """Show the start-up screen for ``ANVEGIS_SPLASH_SECONDS`` (blocks; no-op when 0)."""
    from anvegis.config.settings import get_settings

    seconds = (settings or get_settings()).ui.splash_seconds
    if seconds <= 0 or QApplication.instance() is None:
        return
    SplashScreen(seconds).run()
