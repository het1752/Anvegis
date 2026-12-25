"""Safe names for files received from the network."""

from __future__ import annotations

import os
import unicodedata

MAX_NAME_CHARS = 120  # keeps the full path far below the Windows 260-character limit in normal folders
_MAX_EXT_CHARS = 16
_WINDOWS_INVALID = '<>:"|?*'
_WINDOWS_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
)
_BAD_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Zl", "Zp"})


def is_windows_reserved(stem: str) -> bool:
    return stem.rstrip(" .").upper() in _WINDOWS_RESERVED


def sanitize_received_filename(raw) -> str:
    """Turn a file name chosen by the SENDER into one that is safe to create in the receive folder.

    * only the last path component is kept (``/`` and ``\\\\`` are both separators)
    * control characters, zero-width characters and the right-to-left override are removed
      (``invoice\\u202egpj.exe`` would otherwise display as ``invoiceexe.jpg``)
    * characters Windows forbids (including ``:``, which would create an alternate data stream) become ``_``
    * trailing dots / spaces are dropped, device names (CON, NUL, COM1 ...) get a ``_`` prefix
    * the length is capped, the extension is kept
    """
    text = str(raw if raw is not None else "").replace("\\", "/")
    text = os.path.basename(text)
    text = unicodedata.normalize("NFC", text)
    out = []
    for ch in text:
        cat = unicodedata.category(ch)
        if cat in _BAD_CATEGORIES:
            continue
        if cat == "Zs":
            ch = " "
        elif ch in _WINDOWS_INVALID:
            ch = "_"
        out.append(ch)
    name = "".join(out).strip(" .")
    if not name:
        return "file"
    stem, ext = os.path.splitext(name)
    if len(ext) > _MAX_EXT_CHARS:
        stem, ext = name[: MAX_NAME_CHARS - _MAX_EXT_CHARS], ""
    stem = stem[: max(1, MAX_NAME_CHARS - len(ext))].rstrip(" .") or "file"
    if is_windows_reserved(stem):
        stem = "_" + stem
    return stem + ext
