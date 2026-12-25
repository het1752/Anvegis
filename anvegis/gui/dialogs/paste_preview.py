"""Shown when you paste a picture (e.g. a screenshot) into a chat: look at it, then send or cancel."""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QImage, QPixmap
from PyQt5.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from anvegis.gui.icons import make_app_icon

PREVIEW_MAX = (420, 320)  # px


class PastePreviewDialog(QDialog):
    def __init__(self, image: QImage, to_name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Send picture")
        self.setWindowIcon(make_app_icon())
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Send this picture to {to_name}?"))
        pic = QLabel()
        pic.setAlignment(Qt.AlignCenter)
        pm = QPixmap.fromImage(image)
        pic.setPixmap(pm.scaled(*PREVIEW_MAX, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        lay.addWidget(pic)
        info = QLabel(f"{image.width()} \u00d7 {image.height()} px")
        info.setObjectName("Muted")
        info.setAlignment(Qt.AlignCenter)
        lay.addWidget(info)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("Secondary")
        cancel.clicked.connect(self.reject)
        send = QPushButton("Send")
        send.setDefault(True)
        send.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(send)
        lay.addLayout(row)
