"""Inline player for voice messages (play / pause, seek bar, time)."""

from __future__ import annotations

from PyQt5.QtCore import Qt, QUrl
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QSlider, QToolButton, QWidget

from anvegis.domain.voice import format_duration
from anvegis.gui.icons import icon_pixmap

try:
    from PyQt5.QtMultimedia import QMediaContent, QMediaPlayer

    AUDIO_AVAILABLE = True
except ImportError:  # QtMultimedia not installed: voice messages fall back to a plain file card
    AUDIO_AVAILABLE = False


class VoicePlayer(QWidget):
    """One voice message. The media player is created on the first click, so a chat full of voice
    messages costs nothing until you press play. Only one message plays at a time."""

    _current: VoicePlayer | None = None

    def __init__(self, path: str, duration: float, fg: str = "#ffffff", parent=None):
        super().__init__(parent)
        self._path, self._duration, self._fg = path, duration, fg
        self._player = None
        self._seeking = False
        self.setStyleSheet("background: transparent;")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.btn = QToolButton()
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.setFixedSize(30, 30)
        self.btn.setStyleSheet(
            "QToolButton { background: rgba(255,255,255,0.22); border: 1px solid rgba(255,255,255,0.35); border-radius: 2px; }"
        )
        self.btn.clicked.connect(self.toggle)
        self._set_icon(False)
        lay.addWidget(self.btn)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, max(1, int(duration * 1000)))
        self.slider.setMinimumWidth(110)
        self.slider.sliderPressed.connect(self._seek_start)
        self.slider.sliderReleased.connect(self._seek_end)
        lay.addWidget(self.slider, 1)
        self.time_lbl = QLabel(f"0:00 / {format_duration(duration)}")
        self.time_lbl.setStyleSheet(f"color: {fg}; font-size: 8pt;")
        lay.addWidget(self.time_lbl)

    # ---- UI helpers -----------------------------------------------------
    def _set_icon(self, playing: bool):
        self.btn.setIcon(QIcon(icon_pixmap("pause" if playing else "play", self._fg, 18)))
        self.btn.setToolTip("Pause" if playing else "Play voice message")

    def _ensure_player(self):
        if self._player is None:
            self._player = QMediaPlayer(self)
            self._player.setMedia(QMediaContent(QUrl.fromLocalFile(self._path)))
            self._player.positionChanged.connect(self._on_position)
            self._player.stateChanged.connect(self._on_state)
            self._player.error.connect(self._on_error)
        return self._player

    # ---- slots (bound methods on purpose, see chat_window.py) -----------
    def toggle(self):
        player = self._ensure_player()
        if player.state() == QMediaPlayer.PlayingState:
            player.pause()
            return
        other = VoicePlayer._current
        if other is not None and other is not self:
            try:
                other.pause()
            except RuntimeError:  # that bubble was destroyed while it was playing
                pass
        VoicePlayer._current = self
        if player.state() == QMediaPlayer.StoppedState:
            player.setPosition(0)
        player.play()

    def pause(self):
        if self._player is not None:
            self._player.pause()

    def _on_state(self, state):
        self._set_icon(state == QMediaPlayer.PlayingState)
        if state == QMediaPlayer.StoppedState:
            self.slider.setValue(0)
            self.time_lbl.setText(f"0:00 / {format_duration(self._duration)}")

    def _on_position(self, ms: int):
        if not self._seeking:
            self.slider.setValue(ms)
        self.time_lbl.setText(f"{format_duration(ms / 1000)} / {format_duration(self._duration)}")

    def _on_error(self, *_):
        self.btn.setToolTip("This computer cannot play the voice message (no audio codec / device).")

    def _seek_start(self):
        self._seeking = True

    def _seek_end(self):
        self._seeking = False
        if self._player is not None:
            self._player.setPosition(self.slider.value())
