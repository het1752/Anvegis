"""Shared chat-window behaviour: header, transcript, input, typing announcements, 'viewed' tracking."""

from __future__ import annotations

import threading
import time

from PyQt5.QtCore import QEvent, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QImage, QKeySequence
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QShortcut,
    QVBoxLayout,
    QWidget,
)

from anvegis.config.settings import get_settings
from anvegis.gui import theme
from anvegis.gui.icons import IconButton, icon_pixmap, make_app_icon, make_badge
from anvegis.gui.widgets.chat_view import ChatView
from anvegis.gui.widgets.common import ClickableFrame, PlainLabel
from anvegis.gui.widgets.emoji_popup import EmojiPopup
from anvegis.gui.widgets.message_input import MessageInput
from anvegis.storage.chat_settings import DISAPPEAR_CHOICES, ttl_label

MUTE_CHOICES = (("1 hour", 3600), ("8 hours", 8 * 3600), ("1 week", 7 * 24 * 3600), ("Always", -1))


class SearchEdit(QLineEdit):
    """Search box of a chat: Enter = previous (older) hit, Shift+Enter = next (newer), Esc = close."""

    older = pyqtSignal()
    newer = pyqtSignal()
    closed = pyqtSignal()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            (self.newer if e.modifiers() & Qt.ShiftModifier else self.older).emit()
            return
        if e.key() == Qt.Key_Escape:
            self.closed.emit()
            return
        super().keyPressEvent(e)


class ChatWindowBase(QWidget):
    mute_chosen = pyqtSignal(int)  # seconds to mute for; -1 = always; 0 = unmute
    style_chosen = pyqtSignal(object)  # the new wallpaper / bubble colour of this chat (a dict)
    unblock_requested = pyqtSignal()  # the "Unblock" button of the blocked bar
    draft_changed = pyqtSignal(str)  # the unsent text of this chat changed (debounced); "" = no draft
    closed = pyqtSignal(object)
    activated = pyqtSignal(object)

    def __init__(self, title: str, group: bool, engine, show_sender: bool, conv_key: str):
        super().__init__()
        self.engine = engine
        self._ui = get_settings().ui
        self.conv_key = conv_key
        self.setWindowTitle(f"Anvegis - {title}")
        self.setWindowIcon(make_app_icon())
        self.resize(660, 600)
        self.setMinimumSize(440, 380)
        self._last_typing_sent = 0.0
        self._typing_idle = QTimer(self)  # stop "typing..." if you pause for a few seconds
        self._typing_idle.setSingleShot(True)
        self._typing_idle.timeout.connect(self._stop_typing)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- header (click = profile / members) ----
        self.header = ClickableFrame()
        self.header.setObjectName("HeaderBar")
        self.header.setCursor(Qt.PointingHandCursor)
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(12, 8, 12, 8)
        hl.setSpacing(10)
        self.badge_holder = QHBoxLayout()
        self._header_args = (group, conv_key if group else None)
        self.badge_holder.addWidget(make_badge(title, 40, group=group, seed=conv_key if group else None))
        hl.addLayout(self.badge_holder)
        col = QVBoxLayout()
        col.setSpacing(0)
        self.header_col = col
        self.title_lbl = PlainLabel(title)
        self.title_lbl.setObjectName("Title")
        col.addWidget(self.title_lbl)
        self.sub_lbl = QLabel("")
        self.sub_lbl.setStyleSheet("font-size: 8.5pt;")
        col.addWidget(self.sub_lbl)
        hl.addLayout(col, 1)
        lock = QLabel()
        lock.setPixmap(icon_pixmap("lock", theme.COLORS["muted_fg"], 14))
        lock.setToolTip("End-to-end encrypted: ML-KEM-768 + AES-256-GCM, identities signed with ML-DSA-65")
        hl.addWidget(lock)
        self._lock_lbl = lock
        root.addWidget(self.header)
        line = QFrame()
        line.setObjectName("GradLine")
        root.addWidget(line)

        # ---- in-chat search (Ctrl+F) ----
        self.search_bar = QFrame()
        self.search_bar.setObjectName("SearchBar")
        sbl = QHBoxLayout(self.search_bar)
        sbl.setContentsMargins(10, 6, 10, 6)
        sbl.setSpacing(6)
        self.search_edit = SearchEdit()
        self.search_edit.setPlaceholderText("Search in this chat...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._run_search)
        self.search_edit.older.connect(self._older_match)
        self.search_edit.newer.connect(self._newer_match)
        self.search_edit.closed.connect(self.close_search)
        sbl.addWidget(self.search_edit, 1)
        self.search_count = QLabel("")
        self.search_count.setObjectName("Hint")
        self.search_count.setMinimumWidth(46)
        self.search_count.setAlignment(Qt.AlignCenter)
        sbl.addWidget(self.search_count)
        self.search_up = IconButton("up", "Previous (older) match  \u00b7  Enter", 16)
        self.search_up.clicked.connect(self._older_match)
        self.search_down = IconButton("down", "Next (newer) match  \u00b7  Shift+Enter", 16)
        self.search_down.clicked.connect(self._newer_match)
        self.search_close = IconButton("close", "Close search  \u00b7  Esc", 16)
        self.search_close.clicked.connect(self.close_search)
        for b in (self.search_up, self.search_down, self.search_close):
            sbl.addWidget(b)
        self.search_bar.hide()
        root.addWidget(self.search_bar)
        self._matches = []
        self._match_pos = -1

        # ---- pinned message ----
        self.pin_bar = ClickableFrame()
        self.pin_bar.setObjectName("PinBar")
        self.pin_bar.setCursor(Qt.PointingHandCursor)
        pbl = QHBoxLayout(self.pin_bar)
        pbl.setContentsMargins(12, 6, 6, 6)
        pbl.setSpacing(8)
        self.pin_icon = QLabel()
        pbl.addWidget(self.pin_icon)
        self.pin_lbl = QLabel("")
        self.pin_lbl.setTextFormat(Qt.RichText)
        pbl.addWidget(self.pin_lbl, 1)
        self.pin_close = IconButton("close", "Unpin", 16)
        self.pin_close.clicked.connect(self._unpin_current)
        pbl.addWidget(self.pin_close)
        self.pin_bar.clicked.connect(self._jump_to_pinned)
        self.pin_bar.hide()
        root.addWidget(self.pin_bar)
        self._pin_id = None

        self.actions_bar = QWidget()
        self.actions_row = QHBoxLayout(self.actions_bar)
        self.actions_row.setContentsMargins(10, 6, 10, 0)
        self.actions_bar.hide()
        root.addWidget(self.actions_bar)

        self.view = ChatView(show_sender=show_sender)
        root.addWidget(self.view, 1)

        # ---- progress (hidden until a transfer runs) ----
        self.progress_frame = QFrame()
        pl = QHBoxLayout(self.progress_frame)
        pl.setContentsMargins(12, 6, 12, 0)
        pcol = QVBoxLayout()
        pcol.setSpacing(3)
        self.progress_label = QLabel("")
        self.progress_label.setObjectName("Hint")
        pcol.addWidget(self.progress_label)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setTextVisible(False)
        pcol.addWidget(self.progress)
        pl.addLayout(pcol, 1)
        self.cancel_btn = IconButton("close", "Cancel transfer", 18)
        pl.addWidget(self.cancel_btn)
        self.progress_frame.hide()
        root.addWidget(self.progress_frame)

        # ---- "replying to ..." / "editing message" bar ----
        self.compose_bar = QFrame()
        self.compose_bar.setObjectName("ComposeBar")
        cbl = QHBoxLayout(self.compose_bar)
        cbl.setContentsMargins(12, 6, 6, 6)
        cbl.setSpacing(8)
        self.compose_icon = QLabel()
        cbl.addWidget(self.compose_icon)
        self.compose_lbl = QLabel("")
        self.compose_lbl.setTextFormat(Qt.RichText)
        cbl.addWidget(self.compose_lbl, 1)
        self.compose_close = IconButton("close", "Cancel  \u00b7  Esc", 16)
        self.compose_close.clicked.connect(self._cancel_compose)
        cbl.addWidget(self.compose_close)
        self.compose_bar.hide()
        root.addWidget(self.compose_bar)
        # ---- shown instead of writing when I blocked this person ----
        self.blocked_bar = QFrame()
        self.blocked_bar.setObjectName("BlockedBar")
        bbl = QHBoxLayout(self.blocked_bar)
        bbl.setContentsMargins(12, 8, 8, 8)
        self.blocked_lbl = QLabel("")
        self.blocked_lbl.setWordWrap(True)
        bbl.addWidget(self.blocked_lbl, 1)
        unblock = QPushButton("Unblock")
        unblock.clicked.connect(self.unblock_requested)
        bbl.addWidget(unblock)
        self.blocked_bar.hide()
        root.addWidget(self.blocked_bar)
        self._reply_ref = None
        self._edit_id = None
        self._edit_orig = ""
        self._compose_mode = ""

        self.tool_row = QHBoxLayout()
        self.tool_row.setContentsMargins(10, 6, 10, 0)
        self.tool_row.setSpacing(2)
        root.addLayout(self.tool_row)

        row = QHBoxLayout()
        row.setContentsMargins(10, 6, 10, 10)
        row.setSpacing(8)
        self.input = MessageInput()
        self.input.max_chars = self.engine.cfg.limits.message_max_chars
        self.input.submit.connect(self.send_message)
        self.input.textChanged.connect(self._on_text_changed)
        row.addWidget(self.input, 1)
        self.send_btn = IconButton("send", "Send (Enter)", 18, color_key="white")
        self.send_btn.setObjectName("Send")
        self.send_btn.setFixedSize(40, 40)
        self.send_btn.clicked.connect(self.send_message)
        row.addWidget(self.send_btn, 0, Qt.AlignBottom)
        root.addLayout(row)

        theme.register(self)
        self.emoji_btn = IconButton("emoji", "Emoji")
        self.emoji_btn.clicked.connect(self._show_emoji)
        self.tool_row.addWidget(self.emoji_btn)
        self.search_btn = IconButton("search", "Search in this chat  (Ctrl+F)")
        self.search_btn.clicked.connect(self.open_search)
        self.tool_row.addWidget(self.search_btn)
        self.mute_btn = IconButton("bell", "Mute notifications")
        self.mute_btn.clicked.connect(self._mute_menu)
        self.tool_row.addWidget(self.mute_btn)
        self.style_btn = IconButton("palette", "Theme & wallpaper of this chat")
        self.style_btn.clicked.connect(self._style_dialog)
        self.tool_row.addWidget(self.style_btn)
        self.timer_btn = IconButton("timer", "Disappearing messages")
        self.timer_btn.clicked.connect(self._timer_menu)
        self.tool_row.addWidget(self.timer_btn)
        self.style_state = lambda: {}  # MainWindow replaces it: this chat's saved look
        self.mute_state = lambda: False  # MainWindow replaces it: is this chat muted right now?
        self._emoji = None
        self.view.delete_requested.connect(self._confirm_delete_one)
        self.view.info_requested.connect(self._open_info)
        self.view.reply_requested.connect(self._begin_reply)
        self.view.edit_requested.connect(self._begin_edit)
        self.view.delete_all_requested.connect(self._delete_for_everyone)
        self.view.reaction_requested.connect(self._react)
        self.view.forward_requested.connect(self._forward)
        self.view.pin_requested.connect(self._toggle_pin)
        self.view.star_requested.connect(self._toggle_star)
        self._draft_timer = QTimer(self)
        self._draft_timer.setSingleShot(True)
        self._draft_timer.setInterval(600)
        self._draft_timer.timeout.connect(self._emit_draft)
        self.input.textChanged.connect(self._schedule_draft)
        self.input.image_pasted.connect(self._on_image_pasted)
        self.input.files_pasted.connect(self._on_files_pasted)
        QShortcut(QKeySequence.Find, self, activated=self.open_search)
        self._style_bars()

    # ---- helpers ----
    def _show_emoji(self):
        if self._emoji is None:
            self._emoji = EmojiPopup(self)
            self._emoji.chosen.connect(self._insert_emoji)
        p = self.emoji_btn.mapToGlobal(self.emoji_btn.rect().topLeft())
        self._emoji.adjustSize()
        self._emoji.move(p.x(), p.y() - self._emoji.sizeHint().height() - 6)
        self._emoji.show()

    def _insert_emoji(self, ch: str):
        self.input.insertPlainText(ch)
        self.input.setFocus()

    def _on_text_changed(self):
        if not self.input.toPlainText().strip():
            self._stop_typing()  # box emptied (sent or deleted)
            return
        self._typing_idle.start(self._ui.typing_idle_ms)
        if time.time() - self._last_typing_sent > self._ui.typing_throttle_s:
            self._last_typing_sent = time.time()
            threading.Thread(target=self._send_typing, daemon=True).start()

    def _stop_typing(self):
        self._typing_idle.stop()
        if self._last_typing_sent:
            self._last_typing_sent = 0.0
            threading.Thread(target=self._send_typing, args=(False,), daemon=True).start()

    def _send_typing(self, typing: bool = True): ...

    def is_viewed(self) -> bool:
        """A chat counts as 'seen' while its window is open and not minimized -
        you don't have to click it (like a chat open on screen)."""
        return self.isVisible() and not self.isMinimized()

    def _sync_viewing(self):
        viewed = self.is_viewed()
        self.engine.set_viewing(self.conv_key, viewed)
        if viewed:
            self.on_focus()  # send read receipts for everything on screen
            self.activated.emit(self)  # clears the unread badge

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self._sync_viewing)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.engine.set_viewing(self.conv_key, False)
        self.flush_draft()  # a half-written message is saved the moment the window goes away

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.WindowStateChange:
            self._sync_viewing()

    def event(self, e):
        if e.type() == QEvent.WindowActivate:
            self._sync_viewing()
        return super().event(e)

    def on_focus(self): ...

    def closeEvent(self, e):
        self.engine.set_viewing(self.conv_key, False)
        self.closed.emit(self)
        e.accept()

    # ---- sending: plain message, reply, or edit ----
    def send_message(self):
        text = self.input.toPlainText().strip()
        if not text:
            return
        try:
            self.engine.check_message_length(text)
        except ValueError as e:
            QMessageBox.information(self, "Message too long", str(e))
            return
        self._stop_typing()
        if self._edit_id:
            mid, orig = self._edit_id, self._edit_orig
            self._reset_compose()
            self.input.clear()
            if text != orig:
                if not self.engine.edit_message(self.conv_key, mid, text, self._gid()):
                    QMessageBox.information(self, "Edit message", "This message can no longer be edited.")
                self.render_messages()
            return
        ref = self._reply_ref
        self._reset_compose()
        self.input.clear()
        self._do_send(text, ref)

    def _do_send(self, text: str, reply_ref): ...
    def _gid(self) -> str:
        return ""

    def _entry(self, idx: int):
        entries = getattr(self, "entries", [])
        return entries[idx] if 0 <= idx < len(entries) else None

    def _begin_reply(self, idx: int):
        e = self._entry(idx)
        if not e or e.get("deleted"):
            return
        self._reset_compose()
        self._reply_ref = self.engine.reply_ref(e)
        who = "yourself" if e["sender"] == self.engine.my_name else self.engine.sender_label(e["sender"])
        self._show_compose("reply", f"Replying to {who}", self._reply_ref["text"] or "message")
        self.input.setFocus()

    def _begin_edit(self, idx: int):
        e = self._entry(idx)
        if not self.engine.can_edit(e):
            QMessageBox.information(self, "Edit message", "This message can no longer be edited.")
            return
        self._reset_compose()
        self._edit_id, self._edit_orig = e["id"], e["text"]
        self._show_compose("edit", "Editing message", e["text"])
        self.input.setPlainText(e["text"])
        cur = self.input.textCursor()
        cur.movePosition(cur.End)
        self.input.setTextCursor(cur)
        self.input.setFocus()

    def _delete_for_everyone(self, idx: int):
        e = self._entry(idx)
        if not e or e["sender"] != self.engine.my_name:
            return
        r = QMessageBox.question(
            self,
            "Delete for everyone",
            "Delete this message for everyone?\n\nIt disappears on the other devices too (on those that are "
            "offline right now, as soon as they are back).",
        )
        if r == QMessageBox.Yes:
            self.engine.delete_message_for_everyone(self.conv_key, e["id"], self._gid())
            self.render_messages()

    def set_avatar(self, avatar):
        """Show a new profile / group photo (base64, or None = initials / symbol) in the header."""
        if avatar == getattr(self, "_avatar", None):
            return
        self._avatar = avatar
        group, seed = self._header_args
        while self.badge_holder.count():
            it = self.badge_holder.takeAt(0)
            if it.widget():
                it.widget().hide()
                it.widget().deleteLater()
        self.badge_holder.addWidget(
            make_badge(self.title_lbl.text(), 40, group=group, seed=seed, avatar=avatar, viewable=True)
        )

    def _show_compose(self, mode: str, title: str, text: str):
        self._compose_mode = mode
        text = (text or "").replace("\n", " ")
        if len(text) > 90:
            text = text[:89] + "\u2026"
        import html as _html

        self.compose_icon.setPixmap(icon_pixmap("reply" if mode == "reply" else "edit", theme.COLORS["highlight"], 16))
        self.compose_lbl.setText(
            f"<b style='color:{theme.COLORS['highlight']}'>{_html.escape(title)}</b><br>"
            f"<span style='color:{theme.COLORS['muted_fg']}'>{_html.escape(text)}</span>"
        )
        self.compose_bar.show()

    def _reset_compose(self):
        self._reply_ref = None
        self._edit_id = None
        self._edit_orig = ""
        self._compose_mode = ""
        self.compose_bar.hide()

    def _cancel_compose(self):
        was_edit = bool(self._edit_id)
        self._reset_compose()
        if was_edit:
            self.input.clear()
        self.input.setFocus()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            if self._compose_mode:
                self._cancel_compose()
                return
            if self.search_bar.isVisible():
                self.close_search()
                return
        super().keyPressEvent(e)

    # ---- search inside this chat ----
    def open_search(self):
        self.search_bar.show()
        self.search_edit.setFocus()
        self.search_edit.selectAll()
        self._run_search()

    def close_search(self):
        self.search_bar.hide()
        self._matches, self._match_pos = [], -1
        self.search_count.setText("")
        self.view.highlight_only(None)
        self.input.setFocus()

    def _run_search(self, _text: str = ""):
        q = self.search_edit.text()
        self._matches = self.view.find_ids(q)
        self._match_pos = len(self._matches) - 1  # start at the newest hit
        self._show_match()

    def _show_match(self):
        n = len(self._matches)
        if not self.search_edit.text().strip():
            self.search_count.setText("")
            self.view.highlight_only(None)
            return
        if not n:
            self.search_count.setText("0")
            self.view.highlight_only(None)
            return
        self.search_count.setText(f"{self._match_pos + 1}/{n}")
        mid = self._matches[self._match_pos]
        self.view.scroll_to_id(mid, flash=False)
        self.view.highlight_only(mid)

    def _older_match(self):
        if self._matches:
            self._match_pos = (self._match_pos - 1) % len(self._matches)
            self._show_match()

    def _newer_match(self):
        if self._matches:
            self._match_pos = (self._match_pos + 1) % len(self._matches)
            self._show_match()

    # ---- reactions / forward / pin ----
    def _react(self, idx: int, emoji: str):
        e = self._entry(idx)
        if e and not e.get("deleted"):
            self.engine.react(self.conv_key, e["id"], emoji, self._gid())
            self.render_messages()

    def _forward(self, idx: int):
        from anvegis.gui.dialogs.forward_dialog import ForwardDialog

        e = self._entry(idx)
        if not e or e.get("deleted"):
            return
        dlg = ForwardDialog(self.engine, e, self)
        if not dlg.exec_():
            return
        skipped = self.engine.forward_entry(e, dlg.targets)
        if skipped:
            QMessageBox.information(
                self,
                "Forward message",
                "Not everything could be forwarded: a file can only go to a person (and the file must still exist).",
            )

    def _toggle_pin(self, idx: int, on: bool):
        e = self._entry(idx)
        if e and not e.get("deleted"):
            if not self.engine.set_pin(self.conv_key, e["id"], on, self._gid()):
                QMessageBox.information(self, "Pin message", "Only group admins can pin messages.")
            self.render_messages()

    def _unpin_current(self):
        if self._pin_id:
            self.engine.set_pin(self.conv_key, self._pin_id, False, self._gid())
            self.render_messages()

    def _jump_to_pinned(self):
        if self._pin_id:
            self.view.scroll_to_id(self._pin_id)

    def _refresh_pin(self):
        """Show / hide the pinned-message bar under the header (called after every render)."""
        e = self.engine.pinned_entry(self.conv_key)
        if not e:
            self._pin_id = None
            self.pin_bar.hide()
            return
        self._pin_id = e["id"]
        import html as _html

        who = "You" if e["sender"] == self.engine.my_name else self.engine.sender_label(e["sender"])
        text = ("File: " + e["text"]) if e.get("kind") == "file" else e["text"].replace("\n", " ")
        if len(text) > 70:
            text = text[:69] + "\u2026"
        c = theme.COLORS
        self.pin_icon.setPixmap(icon_pixmap("pin", c["highlight"], 16))
        self.pin_lbl.setText(
            f"<b style='color:{c['highlight']}'>Pinned</b> &nbsp;<span style='color:{c['muted_fg']}'>"
            f"{_html.escape(who)}: {_html.escape(text)}</span>"
        )
        self.pin_close.setVisible(self.engine.can_pin(self._gid()))
        self.pin_bar.show()

    # ---- theme & wallpaper (per chat, only for me) ----
    def apply_style(self):
        self.view.set_style(self.style_state())

    def _style_dialog(self):
        from anvegis.gui.dialogs.chat_style_dialog import ChatStyleDialog

        dlg = ChatStyleDialog(self.style_state(), self.title_lbl.text(), self)
        if dlg.exec_():
            self.style_chosen.emit(dlg.result_style())

    # ---- star ----
    def _toggle_star(self, idx: int, on: bool):
        e = self._entry(idx)
        if e and not e.get("deleted"):
            self.engine.set_star(self.conv_key, e["id"], on)
            self.render_messages()

    # ---- disappearing messages ----
    def update_timer_icon(self):
        ttl = self.engine.chat_settings.ttl(self.conv_key)
        self.timer_btn.set_icon_name("timer_on" if ttl else "timer")
        self.timer_btn.setToolTip(f"Disappearing messages: {ttl_label(ttl)}")

    def _timer_menu(self):
        m = QMenu(self)
        current = self.engine.chat_settings.ttl(self.conv_key)
        actions = {}
        for ttl in DISAPPEAR_CHOICES:
            a = m.addAction("Off" if ttl == 0 else f"After {ttl_label(ttl)}")
            a.setCheckable(True)
            a.setChecked(ttl == current)
            actions[a] = ttl
        chosen = m.exec_(self.timer_btn.mapToGlobal(self.timer_btn.rect().bottomLeft()))
        if chosen in actions:
            ok, why = self.engine.set_disappearing(self.conv_key, actions[chosen], self._gid())
            if not ok:
                QMessageBox.information(self, "Disappearing messages", why)
            self.render_messages()

    # ---- drafts: the unsent text of a chat is kept ----
    def restore_draft(self, text: str):
        if text and not self.input.toPlainText():
            self.input.blockSignals(True)
            self.input.setPlainText(text)
            self.input.blockSignals(False)
            cur = self.input.textCursor()
            cur.movePosition(cur.End)
            self.input.setTextCursor(cur)

    def _schedule_draft(self):
        if not self._edit_id:  # editing an old message is not a draft
            self._draft_timer.start()

    def _emit_draft(self):
        if not self._edit_id:
            self.draft_changed.emit(self.input.toPlainText())

    def flush_draft(self):
        if self._draft_timer.isActive():
            self._draft_timer.stop()
            self._emit_draft()

    # ---- mute ----
    def update_blocked(self):
        """A person I blocked: no writing (the bar explains and offers Unblock)."""
        blocked = self.engine.is_blocked(self.conv_key)
        self.blocked_bar.setVisible(blocked)
        self.input.setEnabled(not blocked)
        if blocked:
            self.blocked_lbl.setText(
                f"You blocked {self.title_lbl.text()}. Nothing they send reaches you and nothing you write reaches them."
            )

    def update_mute_icon(self):
        muted = bool(self.mute_state())
        self.mute_btn.set_icon_name("bell_off" if muted else "bell")
        self.mute_btn.setToolTip("Notifications are muted - click to change" if muted else "Mute notifications")

    def _mute_menu(self):
        m = QMenu(self)
        if self.mute_state():
            a_un = m.addAction("Unmute")
            chosen = m.exec_(self.mute_btn.mapToGlobal(self.mute_btn.rect().bottomLeft()))
            if chosen == a_un:
                self.mute_chosen.emit(0)
            return
        actions = {
            m.addAction(f"Mute for {label}" if secs > 0 else "Mute always"): secs for label, secs in MUTE_CHOICES
        }
        chosen = m.exec_(self.mute_btn.mapToGlobal(self.mute_btn.rect().bottomLeft()))
        if chosen in actions:
            self.mute_chosen.emit(actions[chosen])

    # ---- pasting pictures / files ----
    def _can_send_files(self) -> tuple:
        return False, "Files cannot be sent to a group yet. Open a chat with a person to send a picture."

    def send_paths(self, paths: list):  # ChatWindow overrides this
        QMessageBox.information(self, "Send file", self._can_send_files()[1])

    def record_voice(self):
        """Record from the microphone and send the result like any other file (encrypted, verified)."""
        ok, why = self._can_send_files()
        if not ok:
            QMessageBox.information(self, "Voice message", why.replace("Pictures and files", "Voice messages"))
            return
        from anvegis.gui.dialogs.voice_record import VoiceRecordDialog, microphone_problem

        problem = microphone_problem()
        if problem:
            QMessageBox.information(self, "Voice message", problem)
            return
        dlg = VoiceRecordDialog(self)
        if dlg.exec_() and dlg.path:
            self.send_paths([dlg.path])

    def _on_image_pasted(self, image: QImage):
        import os
        import time as _t

        from anvegis.gui.dialogs.paste_preview import PastePreviewDialog
        from anvegis.storage.paths import get_app_base_dir

        ok, why = self._can_send_files()
        if not ok:
            QMessageBox.information(self, "Send picture", why)
            return
        if not PastePreviewDialog(image, self.title_lbl.text(), self).exec_():
            return
        folder = os.path.join(get_app_base_dir(), "Pasted")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, _t.strftime("image-%Y%m%d-%H%M%S.png"))
        if not image.save(path, "PNG"):
            QMessageBox.warning(self, "Send picture", "The picture could not be saved.")
            return
        self.send_paths([path])

    def _on_files_pasted(self, paths: list):
        ok, why = self._can_send_files()
        if not ok:
            QMessageBox.information(self, "Send file", why)
            return
        self.send_paths(paths)

    def jump_to_message(self, mid: str):
        """Scroll to a message and outline it (used by 'search all chats' and quote clicks)."""
        self.view.scroll_to_id(mid)

    def _confirm_delete_one(self, idx: int): ...
    def _open_info(self, idx: int): ...
    def render_messages(self): ...

    def _style_bars(self):
        c = theme.COLORS
        self.compose_bar.setStyleSheet(
            f"QFrame#ComposeBar {{ background: {c['panel_bg_alt']}; border-left: 3px solid {c['highlight']};"
            f" border-radius: 0px; margin: 4px 10px 0 10px; }}"
            f"QFrame#ComposeBar QLabel {{ background: transparent; }}"
        )
        self.search_bar.setStyleSheet(
            f"QFrame#SearchBar {{ background: {c['panel_bg']}; border-bottom: 1px solid {c['border']}; }}"
        )
        self.blocked_bar.setStyleSheet(
            f"QFrame#BlockedBar {{ background: {c['panel_bg_alt']}; border-left: 3px solid {c['danger']};"
            f" border-radius: 0px; margin: 4px 10px 0 10px; }} QFrame#BlockedBar QLabel {{ background: transparent; }}"
        )
        self.pin_bar.setStyleSheet(
            f"QFrame#PinBar {{ background: {c['panel_bg_alt']}; border-bottom: 1px solid {c['border']}; }}"
            f"QFrame#PinBar QLabel {{ background: transparent; }}"
        )

    def retheme(self):
        self._lock_lbl.setPixmap(icon_pixmap("lock", theme.COLORS["muted_fg"], 14))
        self._style_bars()
