"""Full-size image viewer (opened by clicking a picture in a chat)."""

from __future__ import annotations

import os

from PyQt5.QtCore import Qt, QUrl
from PyQt5.QtGui import QDesktopServices, QPixmap
from PyQt5.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout

from anvegis.gui.fileutils import reveal_in_file_manager
from anvegis.gui.icons import make_app_icon
from anvegis.gui.safe_image import open_image_reader


class ImageViewer(QDialog):
    """Shows the picture scaled to fit the window (re-fits when resized). Esc closes."""

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path
        self.setWindowTitle(os.path.basename(path))
        self.setWindowIcon(make_app_icon())
        self.resize(900, 640)
        self.setMinimumSize(320, 240)
        reader = open_image_reader(path)  # PNG / JPEG only, size-checked (see safe_image.py)
        if reader is not None:
            reader.setAutoTransform(True)
            self._pix = QPixmap.fromImage(reader.read())
        else:
            self._pix = QPixmap()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        self.img = QLabel()
        self.img.setAlignment(Qt.AlignCenter)
        self.img.setMinimumSize(1, 1)
        self.img.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        lay.addWidget(self.img, 1)
        row = QHBoxLayout()
        self.info = QLabel(
            f"{os.path.basename(path)}  \u00b7  {self._pix.width()} \u00d7 {self._pix.height()} px"
            if not self._pix.isNull()
            else "This image could not be opened."
        )
        self.info.setObjectName("Muted")
        row.addWidget(self.info, 1)
        b_open = QPushButton("Open with default app")
        b_open.setObjectName("Secondary")
        b_open.clicked.connect(self._open_external)
        b_dir = QPushButton("Show in folder")
        b_dir.setObjectName("Secondary")
        b_dir.clicked.connect(self._show_in_folder)
        b_close = QPushButton("Close")
        b_close.clicked.connect(self.accept)
        for b in (b_open, b_dir, b_close):
            row.addWidget(b)
        lay.addLayout(row)
        self._fit()

    def _fit(self):
        if self._pix.isNull():
            return
        box = self.img.size()
        self.img.setPixmap(self._pix.scaled(box, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def _open_external(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.path))

    def _show_in_folder(self):
        reveal_in_file_manager(self.path)
