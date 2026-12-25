"""Human-readable formatting of sizes, durations and timestamps (WhatsApp-style)."""

from __future__ import annotations

import time

BYTES_PER_KIB = 1024


def format_bytes(n: float) -> str:
    for unit in ["B", "KB", "MB", "GB"]:
        if n < BYTES_PER_KIB:
            return f"{n:.1f}{unit}"
        n /= BYTES_PER_KIB
    return f"{n:.1f}TB"


def format_eta(seconds: float) -> str:
    if seconds < 0 or seconds != seconds:
        return "--:--"
    seconds = int(seconds)
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def format_timestamp(ts: float) -> str:
    if not ts:
        return "\u2014"
    return time.strftime("%d %b %Y, %H:%M", time.localtime(ts))


def format_clock(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def format_day(ts: float) -> str:
    return time.strftime("%A, %d %B %Y", time.localtime(ts))


def format_last_seen(ts: float) -> str:
    """WhatsApp style: 'last seen today at 14:20' / 'yesterday at ...' / '12 Nov at ...'."""
    if not ts:
        return "last seen: not yet"
    now = time.localtime()
    t = time.localtime(ts)
    clock = time.strftime("%H:%M", t)
    if (t.tm_year, t.tm_yday) == (now.tm_year, now.tm_yday):
        return f"last seen today at {clock}"
    y = time.localtime(time.time() - 86400)
    if (t.tm_year, t.tm_yday) == (y.tm_year, y.tm_yday):
        return f"last seen yesterday at {clock}"
    return "last seen " + time.strftime("%d %b", t) + f" at {clock}"


def format_full(ts: float) -> str:
    return time.strftime("%d %b %Y, %H:%M:%S", time.localtime(ts)) if ts else "\u2014"


def format_list_time(ts: float) -> str:
    """Time column of the chat list: today -> HH:MM, yesterday, else date."""
    if not ts:
        return ""
    now = time.localtime()
    t = time.localtime(ts)
    if (t.tm_year, t.tm_yday) == (now.tm_year, now.tm_yday):
        return time.strftime("%H:%M", t)
    y = time.localtime(time.time() - 86400)
    if (t.tm_year, t.tm_yday) == (y.tm_year, y.tm_yday):
        return "Yesterday"
    return time.strftime("%d/%m/%y", t)
