"""Pick the colour of your bubbles and the wallpaper of one chat / group (only for you)."""

from __future__ import annotations

from PyQt5.QtCore import QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from anvegis.gui import chat_style, theme
from anvegis.gui.icons import make_app_icon


def _tile(key: str, size: QSize | None = None) -> QPixmap:
    """Little preview of one wallpaper preset."""
    size = size or QSize(64, 44)
    pm = QPixmap(size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, size.width(), size.height()), 2, 2)
    p.setClipPath(clip)
    chat_style.paint_background(p, QRectF(0, 0, size.width(), size.height()), {"bg": key}, QColor(theme.COLORS["bg"]))
    p.end()
    return pm


class StylePreview(QWidget):
    """Wallpaper + two sample bubbles, so you see what you are choosing."""

    def __init__(self):
        super().__init__()
        self.style = {}
        self.setMinimumHeight(120)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        clip = QPainterPath()
        clip.addRoundedRect(r, 2, 2)
        p.setClipPath(clip)
        chat_style.paint_background(p, r, self.style, QColor(theme.COLORS["bg"]))
        acc = chat_style.accent_colors(self.style) or (ACCENT_DEFAULT[0], ACCENT_DEFAULT[1])
        light = chat_style.is_light_background(self.style)
        # their bubble
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#34352f") if not light else QColor("#ffffff"))
        p.drawRect(QRectF(r.left() + 12, r.top() + 14, 150, 30))
        p.setPen(QColor("#ffffff") if not light else QColor("#1d1d1b"))
        p.drawText(QRectF(r.left() + 24, r.top() + 14, 130, 30), Qt.AlignVCenter, "Hi! How are you?")
        # my bubble
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(acc[0]))
        p.drawRect(QRectF(r.right() - 172, r.top() + 56, 160, 32))
        p.setPen(QColor("#ffffff"))
        p.drawText(QRectF(r.right() - 160, r.top() + 56, 140, 32), Qt.AlignVCenter, "Doing great, thanks")
        p.setClipping(False)
        p.setPen(QPen(QColor(theme.COLORS["border"]), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)


ACCENT_DEFAULT = ("#2f6f4e", "#2f6f4e")


class ChatStyleDialog(QDialog):
    """``style`` after OK: ``{"accent": key, "bg": key, "bg_path": file}`` (``{}`` = back to normal)."""

    def __init__(self, style: dict, title: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Theme & wallpaper - {title}")
        self.setWindowIcon(make_app_icon())
        self.setMinimumWidth(360)
        self.style = dict(style or {})
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        note = QLabel("Only you see this - it does not change anything for the other person.")
        note.setObjectName("Muted")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.preview = StylePreview()
        lay.addWidget(self.preview)

        lay.addWidget(QLabel("Colour of your messages"))
        row = QHBoxLayout()
        row.setSpacing(8)
        self._accent_group = QButtonGroup(self)
        self._accent_group.setExclusive(True)
        for key, (label, a, _b) in chat_style.ACCENTS.items():
            btn = QToolButton()
            btn.setCheckable(True)
            btn.setFixedSize(34, 34)
            btn.setToolTip(label)
            btn.setProperty("key", key)
            btn.setStyleSheet(
                f"QToolButton {{ border-radius: 0px; border: 2px solid transparent; background: {a}; }}"
                f"QToolButton:checked {{ border: 2px solid {theme.COLORS['fg']}; }}"
            )
            self._accent_group.addButton(btn)
            row.addWidget(btn)
            btn.clicked.connect(self._pick_accent)
        row.addStretch(1)
        lay.addLayout(row)

        lay.addWidget(QLabel("Wallpaper"))
        grid = QGridLayout()
        grid.setSpacing(8)
        self._bg_group = QButtonGroup(self)
        self._bg_group.setExclusive(True)
        entries = [("", "Default")] + [(k, v[0]) for k, v in chat_style.BACKGROUNDS.items()]
        for i, (key, label) in enumerate(entries):
            btn = QToolButton()
            btn.setCheckable(True)
            btn.setToolTip(label)
            btn.setProperty("key", key)
            btn.setFixedSize(72, 52)
            if key:
                btn.setIcon(_icon(_tile(key)))
                btn.setIconSize(QSize(64, 44))
            else:
                btn.setText("Default")
            btn.setStyleSheet(
                "QToolButton { border: 2px solid transparent; border-radius: 0px; } QToolButton:checked { border: 2px solid "
                + theme.COLORS["fg"]
                + "; }"
            )
            self._bg_group.addButton(btn)
            grid.addWidget(btn, i // 4, i % 4)
            btn.clicked.connect(self._pick_bg)
        lay.addLayout(grid)
        pic_row = QHBoxLayout()
        self.pic_btn = QPushButton("Use my own picture...")
        self.pic_btn.setObjectName("Secondary")
        self.pic_btn.clicked.connect(self._choose_picture)
        pic_row.addWidget(self.pic_btn)
        self.pic_lbl = QLabel("")
        self.pic_lbl.setObjectName("Muted")
        pic_row.addWidget(self.pic_lbl, 1)
        lay.addLayout(pic_row)

        row = QHBoxLayout()
        reset = QPushButton("Reset")
        reset.setObjectName("Secondary")
        reset.clicked.connect(self._reset)
        row.addWidget(reset)
        row.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("Secondary")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("Save")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)
        self._sync_buttons()

    # ---- selection ----
    def _sync_buttons(self):
        accent = self.style.get("accent") or "violet"
        for b in self._accent_group.buttons():
            b.setChecked(b.property("key") == accent)
        bg = self.style.get("bg") or ""
        for b in self._bg_group.buttons():
            b.setChecked(b.property("key") == bg)
        path = self.style.get("bg_path") or ""
        self.pic_lbl.setText(("\u2713 " + path.rsplit("/", 1)[-1]) if bg == "image" and path else "")
        self.preview.style = self.style
        self.preview.update()

    def _pick_accent(self):
        key = self.sender().property("key")
        if key == "violet":
            self.style.pop("accent", None)
        else:
            self.style["accent"] = key
        self._sync_buttons()

    def _pick_bg(self):
        key = self.sender().property("key")
        if key:
            self.style["bg"] = key
        else:
            self.style.pop("bg", None)
            self.style.pop("bg_path", None)
        self._sync_buttons()

    def _choose_picture(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose a wallpaper", "", "Pictures (*.png *.jpg *.jpeg)"
        )
        if not path:
            return
        try:
            self.style["bg_path"] = chat_style.store_background(path)
        except ValueError as e:
            QMessageBox.warning(self, "Wallpaper", str(e))
            return
        self.style["bg"] = "image"
        self._sync_buttons()

    def _reset(self):
        self.style = {}
        self._sync_buttons()

    def result_style(self) -> dict:
        return dict(self.style)


def _icon(pm: QPixmap):
    from PyQt5.QtGui import QIcon

    return QIcon(pm)
