"""Reveal / open files in the platform's file manager."""

from __future__ import annotations

import logging
import os
import platform
import subprocess

log = logging.getLogger(__name__)


def reveal_in_file_manager(path: str):
    """Opens the system file manager with `path` selected/highlighted if
    the platform supports it, otherwise falls back to just opening the
    file's containing folder."""
    if not path:
        return
    path = os.path.abspath(os.path.expanduser(path))
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    is_file = os.path.isfile(path)
    system = platform.system()

    try:
        if system == "Windows":
            if is_file:
                subprocess.Popen(["explorer", "/select,", path])
            else:
                os.startfile(folder)  # type: ignore[attr-defined]
            return

        if system == "Darwin":
            if is_file:
                subprocess.Popen(["open", "-R", path])
            else:
                subprocess.Popen(["open", folder])
            return

        # Linux/BSD: different file managers expose "select this file"
        # differently (and some don't at all) - try the common ones in
        # order, falling back to just opening the containing folder with
        # whatever the desktop's default handler is.
        if is_file:
            for cmd in (
                ["nautilus", "--select", path],
                ["dolphin", "--select", path],
                ["nemo", path],
                ["pcmanfm", folder],
                ["thunar", folder],
            ):
                try:
                    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return
                except FileNotFoundError:
                    continue
        subprocess.Popen(["xdg-open", folder], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:  # noqa: BLE001 - opening a folder is best effort
        log.debug("could not open the file manager", exc_info=True)
