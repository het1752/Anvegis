"""File-transfer events of the main window (progress, completion, failures).

A mixin of :class:`anvegis.gui.main_window.MainWindow`.
"""

from __future__ import annotations

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QApplication, QMessageBox

from anvegis.engine.files import FILE_PROMPT_TIMEOUT_S
from anvegis.gui.formatting import format_bytes


class TransferEventsMixin:
    # file transfer events (the file itself is a normal message bubble now)
    # ------------------------------------------------------------------
    def _system_line(self, name: str, text: str):
        self.engine.history.append(name, "System", text)
        w = self.chat_windows.get(name)
        if w:
            w.render_messages()
        self._chats_sig = None
        self._schedule_chats_refresh()

    def _file_attention(self, text: str):
        """A desktop banner can be hidden by the system (Do Not Disturb, per-app settings), so also tell the user
        inside the app: a message in the status bar and the taskbar / dock icon asks for attention."""
        self._flash_status(text, 8000)
        if not self.isActiveWindow():
            QApplication.alert(self, 0)

    def on_file_offer(self, req: str, name: str, filename: str, size, gid: str):
        """Someone wants to send a file and 'ask before accepting' is on: queue the question (one box at a time)."""
        if self._locked:  # the app is locked: never show anything, never accept unseen
            self.engine.answer_file_offer(req, False)
            return
        queue = self.__dict__.setdefault("_offer_queue", [])
        queue.append((req, name, filename, size, gid))
        self._notify("Incoming file", f"{name} wants to send you a file")
        self._file_attention(f"{name} wants to send you a file: {filename} - answer the Accept / Decline box")
        self._show_next_offer()

    def _show_next_offer(self):
        if self.__dict__.get("_offer_box_open"):
            return
        queue = self.__dict__.setdefault("_offer_queue", [])
        while queue:
            req, name, filename, size, gid = queue.pop(0)
            if not self.engine.file_offer_pending(req):  # already timed out or the sender gave up
                continue
            self._offer_box_open = True
            box = QMessageBox(self)
            box.setWindowTitle("Incoming file")
            box.setIcon(QMessageBox.Question)
            box.setWindowFlag(Qt.WindowStaysOnTopHint, True)  # never hidden behind another window while it waits
            box.setTextFormat(Qt.PlainText)  # names and file names come from the other person: never rich text
            where = " (to a group chat)" if gid else ""
            try:
                size_txt = format_bytes(size)
            except Exception:  # noqa: BLE001
                size_txt = "?"
            box.setText(f"{name} wants to send you a file{where}:\n\n{filename}\n{size_txt}\n\nSave it to your computer?")
            accept_btn = box.addButton("Accept", QMessageBox.AcceptRole)
            box.addButton("Decline", QMessageBox.RejectRole)
            box.setDefaultButton(box.buttons()[-1])  # Enter = Decline: accepting takes a deliberate click
            timed_out = []

            def _expire(b=box, flag=timed_out):
                flag.append(True)  # closing the box would otherwise look like a click on Decline
                b.close()

            QTimer.singleShot(int(FILE_PROMPT_TIMEOUT_S * 1000), _expire)  # same time the engine waits
            QTimer.singleShot(0, lambda b=box: QApplication.alert(b, 0))  # flash the taskbar entry of the box
            box.exec_()
            if not timed_out:  # a real click (or Esc / the close button = Decline). A timeout is "no answer", not "no".
                self.engine.answer_file_offer(req, box.clickedButton() is accept_btn)
            self._offer_box_open = False
        return

    def on_file_incoming(self, name: str, filename: str, size):
        # No toast here: when a file finishes, on_chat_message / on_group_message bumps the unread count and
        # notifies ("File: x", or "N new messages" for a batch), so a batch is not announced twice.
        pass

    def on_file_progress(self, name: str, direction: str, done, total, speed: float):
        w = self.chat_windows.get(name)
        if w:
            w.show_progress(direction, done, total, speed)

    def on_file_chunks(self, name: str, direction: str, filename: str, verified, total, retries):
        w = self.chat_windows.get(name)
        if w:
            w.update_chunks(direction, verified, total, retries)

    def on_file_done(self, name: str, direction: str, path_or_filename: str):
        w = self.chat_windows.get(name)
        if w:
            w.hide_progress()
            w.render_messages()
        if direction == "recv" and not (w is not None and w.is_viewed()):
            import os

            self._file_attention(f"{self.engine.display_name(name)} sent you a file: {os.path.basename(path_or_filename)}")

    def on_file_failed(self, name: str, direction: str, filename: str, reason: str):
        w = self.chat_windows.get(name)
        if w:
            w.hide_progress()
        verb = "sending" if direction == "send" else "receiving"
        if direction == "send" and reason.startswith("connection lost"):
            self._flash_status(f"Connection to {name} lost - '{filename}' will be sent when they are back")
            return  # not a failure: the file stays queued
        if reason == "cancelled":
            self._system_line(name, f"{verb} '{filename}' cancelled")
        else:
            self._system_line(name, f"{verb} '{filename}' failed: {reason}")
            self._flash_status(f"File transfer with {name} failed: {reason}")

    def on_file_integrity(self, name: str, ok: bool, filename: str):
        if not ok:
            self._system_line(
                name,
                f"WARNING: SHA-256 check FAILED for '{filename}' - the file may be corrupted. "
                f"Ask for it to be sent again.",
            )
            self._notify("Anvegis - File Warning", f"Integrity check failed for {filename}", ("dm", name))
