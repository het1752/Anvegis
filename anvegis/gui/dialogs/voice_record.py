"""Record a voice message from the microphone and hand back a .wav file to send."""

from __future__ import annotations

import os

from PyQt5.QtCore import QBuffer, QIODevice, Qt, QTimer
from PyQt5.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from anvegis.domain.voice import (
    ALLOWED_RATES,
    SAMPLE_WIDTH,
    TARGET_RATE,
    format_duration,
    max_record_seconds,
    new_voice_filename,
    write_wav,
)
from anvegis.storage.paths import get_voice_dir

try:
    from PyQt5.QtMultimedia import QAudioDeviceInfo, QAudioFormat, QAudioInput

    AUDIO_AVAILABLE = True
except ImportError:
    AUDIO_AVAILABLE = False

MIN_SECONDS = 0.5


def microphone_problem() -> str | None:
    """Why recording is impossible right now (None = fine)."""
    if not AUDIO_AVAILABLE:
        return "Qt Multimedia is not installed, so voice messages are not available on this computer."
    if QAudioDeviceInfo.defaultInputDevice().isNull():
        return "No microphone was found. Plug one in (or enable it in the system privacy settings) and try again."
    return None


class VoiceRecordDialog(QDialog):
    """Starts recording as soon as it opens. 'Stop and send' writes ``voice_YYYYMMDD_HHMMSS.wav``
    and exposes its location as ``self.path``."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.path: str | None = None
        self._input = None
        self._buf = None
        self._rate, self._channels = TARGET_RATE, 1
        self._limit = 0
        self._stopped = False
        self.setWindowTitle("Voice message")
        self.setModal(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)
        self.state_lbl = QLabel("Recording...")
        self.state_lbl.setStyleSheet("color: #c0392b; font-weight: bold; font-size: 10pt;")
        self.state_lbl.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.state_lbl)
        self.time_lbl = QLabel("0:00")
        self.time_lbl.setStyleSheet("font-family: Consolas, DejaVu Sans Mono, monospace; font-size: 20pt;")
        self.time_lbl.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.time_lbl)
        hint = QLabel("Speak now. The message is sent over the same encrypted channel as a file.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignCenter)
        lay.addWidget(hint)
        row = QHBoxLayout()
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("Secondary")
        self.cancel_btn.clicked.connect(self.reject)
        self.send_btn = QPushButton("Stop and send")
        self.send_btn.clicked.connect(self._finish)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.send_btn)
        lay.addLayout(row)
        self.setFixedWidth(340)
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._update)
        QTimer.singleShot(0, self._start)

    # ---- recording ------------------------------------------------------
    def _start(self):
        why = microphone_problem()
        if why:
            self._fail(why)
            return
        dev = QAudioDeviceInfo.defaultInputDevice()
        fmt = QAudioFormat()
        fmt.setCodec("audio/pcm")
        fmt.setSampleRate(TARGET_RATE)
        fmt.setChannelCount(1)
        fmt.setSampleSize(16)
        fmt.setByteOrder(QAudioFormat.LittleEndian)
        fmt.setSampleType(QAudioFormat.SignedInt)
        if not dev.isFormatSupported(fmt):
            fmt = dev.nearestFormat(fmt)
        if (
            fmt.codec() != "audio/pcm"
            or fmt.sampleSize() != 8 * SAMPLE_WIDTH
            or fmt.sampleType() != QAudioFormat.SignedInt
            or fmt.byteOrder() != QAudioFormat.LittleEndian
            or fmt.sampleRate() not in ALLOWED_RATES
            or fmt.channelCount() not in (1, 2)
        ):
            self._fail("This microphone does not offer a supported recording format (16-bit PCM).")
            return
        self._rate, self._channels = fmt.sampleRate(), fmt.channelCount()
        self._limit = max_record_seconds(self._rate, self._channels)
        self._buf = QBuffer(self)
        self._buf.open(QIODevice.WriteOnly)
        self._input = QAudioInput(dev, fmt, self)
        self._input.start(self._buf)
        self._tick.start(150)

    def _seconds(self) -> float:
        size = self._buf.size() if self._buf is not None else 0
        return size / float(self._rate * self._channels * SAMPLE_WIDTH)

    def _update(self):
        secs = self._seconds()
        self.time_lbl.setText(f"{format_duration(secs)} / {format_duration(self._limit)}")
        if secs >= self._limit:  # maximum length reached: stop, let the user send what was recorded
            self._stop_input()
            self.state_lbl.setText("Maximum length reached")

    def _stop_input(self):
        if not self._stopped:
            self._stopped = True
            self._tick.stop()
            if self._input is not None:
                self._input.stop()

    def _finish(self):
        self._stop_input()
        secs = self._seconds()
        if secs < MIN_SECONDS:
            self.state_lbl.setText("Too short - hold on a little longer")
            self._stopped = False  # keep going
            self._input.start(self._buf)
            self._tick.start(150)
            return
        pcm = bytes(self._buf.data())
        path = os.path.join(get_voice_dir(), new_voice_filename())
        try:
            write_wav(path, pcm, self._rate, self._channels)
        except OSError as e:
            self._fail(f"Could not save the recording: {e}")
            return
        self.path = path
        self.accept()

    def _fail(self, message: str):
        from PyQt5.QtWidgets import QMessageBox

        self._stop_input()
        QMessageBox.warning(self.parent() or None, "Voice message", message)
        self.reject()

    def reject(self):
        self._stop_input()
        super().reject()
