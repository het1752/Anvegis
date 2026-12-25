"""Voice messages: naming, WAV writing and STRICT validation (no Qt, so it is unit-testable).

A voice message is an ordinary file transfer (so it gets the same ML-KEM / ML-DSA / AES-256-GCM
channel, chunk verification, offline retry for groups ...) of a small PCM ``.wav`` named
``voice_YYYYMMDD_HHMMSS.wav``. The receiving chat shows an inline player only when the file passes
:func:`validate_voice_file`; anything else that merely LOOKS like a voice file stays an ordinary
file card, so a malicious sender cannot feed odd audio formats to the media player.
"""

from __future__ import annotations

import os
import re
import time
import wave

VOICE_PREFIX = "voice_"
_NAME_RE = re.compile(r"^voice_\d{8}_\d{6}( \(\d+\))?\.wav$")

MAX_SECONDS = 300  # 5 minutes
MAX_BYTES = 25 * 1024 * 1024
ALLOWED_RATES = (8000, 11025, 16000, 22050, 32000, 44100, 48000)
TARGET_RATE = 16000  # what the recorder asks the microphone for (mono, 16-bit)
SAMPLE_WIDTH = 2


def new_voice_filename(now: float | None = None) -> str:
    return time.strftime("voice_%Y%m%d_%H%M%S.wav", time.localtime(now if now is not None else time.time()))


def looks_like_voice_name(name: str | None) -> bool:
    return bool(name) and bool(_NAME_RE.match(os.path.basename(name)))


def write_wav(path: str, pcm: bytes, rate: int = TARGET_RATE, channels: int = 1) -> None:
    with wave.open(path, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(SAMPLE_WIDTH)
        w.setframerate(rate)
        w.writeframes(pcm)


def max_record_seconds(rate: int, channels: int) -> int:
    """Longest recording we allow for this format (capped by time AND by file size)."""
    bytes_per_second = max(1, rate * channels * SAMPLE_WIDTH)
    return int(min(MAX_SECONDS, (MAX_BYTES - 1024) // bytes_per_second))


def validate_voice_file(path: str | None) -> float | None:
    """Duration in seconds if ``path`` is a safe voice message, else None.

    Accepts only: the voice_YYYYMMDD_HHMMSS.wav name, uncompressed 16-bit PCM, mono or stereo,
    a normal sample rate, at most 5 minutes and 25 MB, and a header that matches the file size."""
    if not path or not looks_like_voice_name(path):
        return None
    try:
        size = os.path.getsize(path)
        if size < 44 or size > MAX_BYTES:
            return None
        with wave.open(path, "rb") as w:
            channels, width, rate, frames, comptype = (
                w.getnchannels(),
                w.getsampwidth(),
                w.getframerate(),
                w.getnframes(),
                w.getcomptype(),
            )
    except (OSError, EOFError, wave.Error):
        return None
    if comptype != "NONE" or width != SAMPLE_WIDTH or channels not in (1, 2) or rate not in ALLOWED_RATES:
        return None
    if frames <= 0 or frames * channels * width > size:  # header must not promise more than the file holds
        return None
    seconds = frames / rate
    if seconds > MAX_SECONDS + 1:
        return None
    return seconds


def format_duration(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 60}:{s % 60:02d}"
