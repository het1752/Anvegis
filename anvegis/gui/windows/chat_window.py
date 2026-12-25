"""1:1 chat window: live presence / typing, ticks, offline outbox, drag & drop, verified transfers."""

from __future__ import annotations

import os
import threading
import time

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QFileDialog, QMessageBox

from anvegis.domain.status import status_label
from anvegis.gui import formatting, theme
from anvegis.gui.dialogs.message_info import MessageInfoDialog
from anvegis.gui.dialogs.profile import ProfileDialog
from anvegis.gui.fileutils import reveal_in_file_manager
from anvegis.gui.formatting import format_bytes, format_eta
from anvegis.gui.icons import IconButton
from anvegis.gui.windows.base import ChatWindowBase
from anvegis.gui.windows.rows import build_rows


class ChatWindow(ChatWindowBase):
    def __init__(self, name: str, engine):
        super().__init__(engine.trusted_title(name), False, engine, False, name)
        self.name = name
        self.entries = engine.history.load(name)
        self._info = engine.get_buddy(name)
        self._typing = False
        self._typing_timer = QTimer(self)
        self._typing_timer.setSingleShot(True)
        self._typing_timer.timeout.connect(self._on_typing_expired)
        self._progress_shown_at = 0.0
        self._hide_timer = None
        self._chunks = None
        self.setAcceptDrops(True)
        self.header.clicked.connect(self.show_profile)

        self.mic_btn = IconButton("mic", "Record a voice message")
        self.mic_btn.clicked.connect(self.record_voice)
        self.attach_btn = IconButton("attach", "Send file(s)  (or drag & drop onto this window)")
        self.attach_btn.clicked.connect(self.pick_and_send_file)
        self.folder_btn = IconButton("folder", "Open received files folder")
        self.folder_btn.clicked.connect(self._open_received_folder)
        self.trash_btn = IconButton("trash", "Clear this chat (only on this device)")
        self.trash_btn.clicked.connect(self._clear_chat)
        for b in (self.mic_btn, self.attach_btn, self.folder_btn, self.trash_btn):
            self.tool_row.addWidget(b)
        self.tool_row.addStretch(1)
        self.cancel_btn.clicked.connect(self._cancel_transfers)

        self.render_messages()
        self.set_presence(self._info)

    # Slots are bound methods on purpose: a lambda capturing ``self`` creates a reference cycle that
    # lets Python's GC destroy the widget in the middle of Qt event dispatch (segfault).
    def _on_typing_expired(self):
        self.set_peer_typing(False)

    def _open_received_folder(self):
        reveal_in_file_manager(self.engine.receive_dir)

    def _cancel_transfers(self):
        self.engine.cancel_transfers(self.name)

    def show_profile(self):
        ProfileDialog(
            self.name, self.engine.get_buddy(self.name), self.engine.peer_profile(self.name), self, engine=self.engine
        ).exec_()

    def refresh_title(self):
        self.title_lbl.setText(self.engine.trusted_title(self.name))

    # ---- presence ----
    def set_presence(self, info: dict):
        self._info = info or {}
        self._refresh_subtitle()
        online = bool(self._info.get("online"))
        # Attachments stay enabled while the peer is offline: files are queued and delivered on reconnect.
        self.attach_btn.setEnabled(True)
        self.mic_btn.setEnabled(True)
        self.input.setPlaceholderText(
            "Type a message..."
            if online
            else "They're offline \u2014 messages and files wait and are delivered when they're back"
        )

    def set_peer_typing(self, typing: bool):
        self._typing = typing
        if typing:
            self._typing_timer.start(self._ui.typing_expire_ms)
        self._refresh_subtitle()

    def _refresh_subtitle(self):
        c = theme.COLORS
        online = bool(self._info.get("online"))
        if self._typing and online:
            self.sub_lbl.setText("typing\u2026")
            self.sub_lbl.setStyleSheet(f"font-size: 8.5pt; font-style: italic; color: {c['online']};")
        elif online:
            st = status_label(self._info.get("status_emoji"), self._info.get("status_text"))
            self.sub_lbl.setText("\u25cf online" if st == "Online" else f"\u25cf online  \u00b7  {st}")
            self.sub_lbl.setStyleSheet(f"font-size: 8.5pt; color: {c['online']};")
        else:
            self.sub_lbl.setText(formatting.format_last_seen(self._info.get("last_seen")))
            self.sub_lbl.setStyleSheet(f"font-size: 8.5pt; color: {c['muted_fg']};")

    def retheme(self):
        super().retheme()
        self._refresh_subtitle()

    def on_focus(self):
        threading.Thread(target=self.engine.mark_read, args=(self.name,), daemon=True).start()

    def _send_typing(self, typing: bool = True):
        self.engine.send_typing(self.name, typing)

    # ---- transcript ----
    def render_messages(self):
        self.view.set_rows(
            build_rows(
                self.engine.history.snapshot(self.name),  # a copy: engine threads keep changing the live list
                self.engine.my_name,
                [self.name],
                edit_window_s=self.engine.cfg.limits.edit_window_minutes * 60,
                can_pin=True,
                label_of=self.engine.sender_label,
            )
        )
        self._refresh_pin()
        self.update_blocked()
        self.update_timer_icon()
        self.set_avatar((self.engine.peer_profiles.get(self.name) or {}).get("avatar"))

    def add_system_line(self, text: str):
        self.engine.history.append(self.name, "System", text)
        self.render_messages()

    def _open_info(self, idx: int):
        if 0 <= idx < len(self.entries):
            e = self.entries[idx]
            MessageInfoDialog(e, e["sender"] == self.engine.my_name, [self.name], self).exec_()

    def _confirm_delete_one(self, idx: int):
        r = QMessageBox.question(
            self,
            "Delete message",
            f"Delete this message from YOUR device only?\n\nNothing changes on {self.name}'s device.",
        )
        if r == QMessageBox.Yes:
            self.engine.history.delete_at(self.name, {idx})
            self.render_messages()

    def _clear_chat(self):
        if not self.entries:
            return
        r = QMessageBox.question(
            self,
            "Clear chat",
            f"Delete all {len(self.entries)} message(s) from YOUR device only?\n\n{self.name} keeps their copy.",
        )
        if r == QMessageBox.Yes:
            self.engine.history.delete_at(self.name, set(range(len(self.entries))))
            self.render_messages()

    # ---- sending ----
    def _do_send(self, text: str, reply_ref):
        self.engine.queue_text(self.name, text, reply_ref)  # instant: shows with a clock
        self.render_messages()
        threading.Thread(target=self.engine.flush_outbox, args=(self.name,), daemon=True).start()

    def pick_and_send_file(self):
        ok, why = self._can_send_files()
        if not ok:
            QMessageBox.information(self, "Send file", why)
            return
        paths, _ = QFileDialog.getOpenFileNames(self, f"Send file(s) to {self.name}", os.path.expanduser("~"))
        if paths:
            self.send_paths(paths)

    def _can_send_files(self) -> tuple:
        if self.engine.is_blocked(self.name):
            return False, f"You blocked {self.name}. Unblock to send files."
        return True, ""  # offline peers are fine: the file is queued and delivered when they are back

    def send_paths(self, paths: list):
        files = [p for p in paths if os.path.isfile(p)]
        if not files:
            return
        self._chunks = None
        if self._info.get("online"):
            self.show_progress("send", 0, 1, 0)  # offline: no live transfer yet, the file just waits with a clock
        threading.Thread(target=self.engine.send_files, args=(self.name, files), daemon=True).start()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.send_paths(paths)
            e.acceptProposedAction()

    # ---- progress ----
    def update_chunks(self, direction: str, verified, total, retries):
        self._chunks = (verified, total, retries)

    def show_progress(self, direction: str, done, total, speed: float):
        if self._hide_timer:
            self._hide_timer.stop()
            self._hide_timer = None
        if not self.progress_frame.isVisible():
            self.progress_frame.show()
            self._progress_shown_at = time.monotonic()
        pct = int((done / total) * 100) if total else 0
        self.progress.setValue(pct)
        eta = (total - done) / speed if speed > 0 else float("nan")
        verb = "Receiving" if direction == "recv" else "Sending"
        sp = f"{format_bytes(speed)}/s" if speed > 0 else "starting..."
        txt = f"{verb} \u2014 {pct}%  ({format_bytes(done)} / {format_bytes(total)})  @ {sp}"
        if speed > 0:
            txt += f"  ETA {format_eta(eta)}"
        if self._chunks:
            v, n, r = self._chunks
            txt += f"\n\u2713 {v}/{n} chunks SHA-256 verified" + (f"  \u00b7  {r} re-sent" if r else "")
        self.progress_label.setText(txt)

    def hide_progress(self):
        elapsed = time.monotonic() - self._progress_shown_at
        delay = max(0, int((self._ui.min_progress_visible_s - elapsed) * 1000))

        def _do():
            self.progress.setValue(100)
            self.progress_frame.hide()
            self._hide_timer = None

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(_do)
        self._hide_timer.start(delay)
