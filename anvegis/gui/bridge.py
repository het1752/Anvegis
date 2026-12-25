"""Qt signals through which worker threads report to the GUI thread."""

from __future__ import annotations

from PyQt5.QtCore import QObject, pyqtSignal


class Bridge(QObject):
    buddy_updated = pyqtSignal()
    chat_opened = pyqtSignal(str)
    chat_message = pyqtSignal(str, str)
    chat_closed = pyqtSignal(str)
    read_receipt = pyqtSignal(str)

    file_incoming = pyqtSignal(str, str, object)  # name, filename, size
    file_offer = pyqtSignal(str, str, str, object, str)  # request id, name, filename, size, group id ("" = 1:1)
    file_progress = pyqtSignal(str, str, object, object, float)  # name, "send"/"recv", done, total, speed
    file_done = pyqtSignal(str, str, str)  # name, direction, path_or_filename
    file_integrity = pyqtSignal(str, bool, str)  # name, ok, filename
    file_failed = pyqtSignal(str, str, str, str)  # name, direction, filename, reason

    error = pyqtSignal(str)
    security_alert = pyqtSignal(str)
    key_changed = pyqtSignal(str, str, str)  # name, previously trusted fingerprint, new fingerprint
    render_needed = pyqtSignal(str)

    receipt_updated = pyqtSignal(str)  # conversation key (name or #group:id)
    reaction_received = pyqtSignal(
        str, str, str, str
    )  # conversation key, who, emoji, text of MY message they reacted to
    typing = pyqtSignal(str, str, bool)  # name, group_id ("" = 1:1), is_typing
    profile_updated = pyqtSignal(str)
    file_chunks = pyqtSignal(str, str, str, object, object, object)  # name, dir, filename, verified, total, retries

    group_invited = pyqtSignal(str, str, list, str)
    group_message = pyqtSignal(str, str, str)
    group_render_needed = pyqtSignal(str)
