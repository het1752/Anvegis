"""Group chat window: per-member delivery/read info, typing, add member, leave."""

from __future__ import annotations

import os
import re
import threading
import time

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
)

from anvegis.domain.ids import group_history_key
from anvegis.gui import formatting, theme
from anvegis.gui.dialogs.create_group import CreateGroupDialog
from anvegis.gui.dialogs.message_info import MessageInfoDialog
from anvegis.gui.fileutils import reveal_in_file_manager
from anvegis.gui.icons import IconButton
from anvegis.gui.windows.base import ChatWindowBase
from anvegis.gui.windows.rows import build_rows


class GroupWindow(ChatWindowBase):
    left_group = pyqtSignal(str)

    def __init__(self, group_id: str, group_name: str, members: list, engine):
        super().__init__(group_name, True, engine, True, group_history_key(group_id))
        self.group_id = group_id
        self.group_name = group_name
        self.members = members
        self.entries = engine.history.load(self.conv_key)
        self.system_events = []
        self._typing = {}  # member -> QTimer
        self.header.clicked.connect(self.show_members)

        self._init_mentions()
        self.setAcceptDrops(True)
        self.mic_btn = IconButton("mic", "Record a voice message for the group")
        self.mic_btn.clicked.connect(self.record_voice)
        self.attach_btn = IconButton("attach", "Send file(s) to the group  (or drag & drop onto this window)")
        self.attach_btn.clicked.connect(self.pick_and_send_file)
        self.folder_btn = IconButton("folder", "Open received files folder")
        self.folder_btn.clicked.connect(self._open_received_folder)
        for b in (self.mic_btn, self.attach_btn, self.folder_btn):
            self.tool_row.addWidget(b)
        self.names_lbl = QLabel("")  # who is in the group, under the title
        self.header_col.addWidget(self.names_lbl)
        ren = QPushButton("Rename")
        ren.setObjectName("Secondary")
        ren.clicked.connect(self.on_rename)
        photo = QPushButton("Photo")
        photo.setObjectName("Secondary")
        photo.clicked.connect(self.on_group_photo)
        add = QPushButton("Add")
        add.setObjectName("Secondary")
        add.clicked.connect(self.on_add_member)
        rem = QPushButton("Remove")
        rem.setObjectName("Secondary")
        rem.clicked.connect(self.on_remove_member)
        adm = QPushButton("Admins")
        adm.setObjectName("Secondary")
        adm.clicked.connect(self.on_manage_admins)
        leave = QPushButton("Leave")
        leave.setObjectName("Secondary")
        leave.clicked.connect(self.on_leave_group)
        self._admin_buttons = {
            add: "Only group admins can add people.",
            rem: "Only group admins can remove people.",
            adm: "Only group admins can change who is an admin.",
            ren: "Only group admins can rename the group.",
            photo: "Only group admins can change the group photo.",
        }
        for b, tip in (
            (add, "Add a member"),
            (rem, "Remove a member"),
            (adm, "Make / remove admins"),
            (ren, "Rename the group"),
            (photo, "Set the group photo"),
            (leave, "Leave the group"),
        ):
            b.setToolTip(tip)
            b._tip = tip
            self.actions_row.addWidget(b)
        self.actions_row.addStretch(1)
        self.actions_row.addStretch(1)
        self.actions_bar.show()
        self.trash_btn = IconButton("trash", "Clear this group chat (only on this device)")
        self.trash_btn.clicked.connect(self._clear_chat)
        self.tool_row.addWidget(self.trash_btn)
        self.tool_row.addStretch(1)

        self.set_members(members)
        self.render_messages()

    def _others(self):
        return [m for m in self.members if m != self.engine.my_name]

    def set_members(self, members: list):
        self.members = members
        self._refresh_subtitle()

    def _refresh_subtitle(self):
        c = theme.COLORS
        if self._typing:
            self.sub_lbl.setText(
                ", ".join(self.engine.display_name(w) for w in self._typing)
                + (" is typing\u2026" if len(self._typing) == 1 else " are typing\u2026")
            )
            self.sub_lbl.setStyleSheet(f"font-size: 8.5pt; font-style: italic; color: {c['online']};")
            return
        on = sum(1 for m in self._others() if self.engine.is_online(m))
        self.sub_lbl.setText(f"{len(self.members)} members  \u00b7  {on} online")
        self.sub_lbl.setStyleSheet(f"font-size: 8.5pt; color: {c['muted_fg']};")
        names = [("You" if m == self.engine.my_name else self.engine.display_name(m)) for m in sorted(self.members)]
        txt = ", ".join(names)
        self.names_lbl.setText(txt if len(txt) <= 70 else txt[:69] + "\u2026")
        self.names_lbl.setToolTip(", ".join(names))
        self.names_lbl.setStyleSheet(f"font-size: 8pt; color: {c['muted_fg']};")

    def _on_member_typing_expired(self):
        who = self.sender().property("who")
        self.set_member_typing(who, False)

    def set_member_typing(self, who: str, typing: bool):
        t = self._typing.pop(who, None)
        if t:
            t.stop()
        if typing:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setProperty("who", who)
            timer.timeout.connect(self._on_member_typing_expired)
            timer.start(self._ui.typing_expire_ms)
            self._typing[who] = timer
        self._refresh_subtitle()

    def _sync_members(self):
        """Always show the engine's CURRENT member list (so an open window updates at once
        when someone is added - no need to close and reopen it)."""
        info = self.engine.groups.get(self.group_id)
        if info and sorted(info["members"]) != sorted(self.members):
            self.members = list(info["members"])
        if info and info["name"] != self.group_name:  # renamed (here or by another admin)
            self.group_name = info["name"]
            self.title_lbl.setText(info["name"])
            self.setWindowTitle(f"Anvegis - {info['name']}")
        self._apply_permissions()

    def _is_admin(self) -> bool:
        return self.engine.can_manage_group(self.group_id)

    def _apply_permissions(self):
        """Add / remove / admin buttons stay clickable for everybody: a member who is not an admin gets an
        'Admins only' message when pressing one (see ``_need_admin``); the tooltip says why."""
        admin = self._is_admin()
        for b, why in getattr(self, "_admin_buttons", {}).items():
            b.setEnabled(True)
            b.setToolTip(getattr(b, "_tip", "") if admin else why)

    def refresh_presence(self):
        self._sync_members()
        self._refresh_subtitle()

    def show_members(self):
        lines = []
        rec = self.engine.groups.get(self.group_id) or {}
        admins = set(rec.get("admins", []))
        for m in sorted(self.members):
            tag = "  [admin]" if m in admins else ""
            if m == self.engine.my_name:
                lines.append(f"\u25cf {m} (you){tag}")
            else:
                info = self.engine.get_buddy(m)
                lines.append(
                    ("\u25cf " if info.get("online") else "\u25cb ")
                    + self.engine.display_name(m)
                    + tag
                    + ("" if info.get("online") else f"  \u2014 {formatting.format_last_seen(info.get('last_seen'))}")
                )
        QMessageBox.information(self, f"{self.group_name} - members", "\n".join(lines))

    def render_messages(self):
        self._sync_members()
        self._refresh_subtitle()
        self.view.set_rows(
            build_rows(
                self.engine.history.snapshot(self.conv_key),  # a copy: engine threads keep changing the live list
                self.engine.my_name,
                self._others(),
                extra_sys=self.system_events,
                edit_window_s=self.engine.cfg.limits.edit_window_minutes * 60,
                can_pin=self.engine.can_pin(self.group_id),
                mention_names=[m for m in self.members],
                label_of=self.engine.sender_label,
            )
        )
        self._refresh_pin()
        self.update_timer_icon()
        self.set_avatar((self.engine.groups.get(self.group_id) or {}).get("icon"))

    def append_system_line(self, text: str):
        self.system_events.append({"ts": time.time(), "text": text})
        self.render_messages()

    def on_focus(self):
        threading.Thread(target=self.engine.mark_group_read, args=(self.group_id,), daemon=True).start()

    def _send_typing(self, typing: bool = True):
        self.engine.send_group_typing(self.group_id, typing)

    def _open_info(self, idx: int):
        if 0 <= idx < len(self.entries):
            e = self.entries[idx]
            mine = e["sender"] == self.engine.my_name
            MessageInfoDialog(e, mine, self._others() if mine else [], self, group=True, engine=self.engine).exec_()

    def _confirm_delete_one(self, idx: int):
        r = QMessageBox.question(self, "Delete message", "Delete this message from YOUR device only?")
        if r == QMessageBox.Yes:
            self.engine.history.delete_at(self.conv_key, {idx})
            self.render_messages()

    def _clear_chat(self):
        if not self.entries:
            return
        r = QMessageBox.question(
            self, "Clear chat", f"Delete all {len(self.entries)} message(s) in this group from YOUR device only?"
        )
        if r == QMessageBox.Yes:
            self.engine.history.delete_at(self.conv_key, set(range(len(self.entries))))
            self.render_messages()

    def _gid(self) -> str:
        return self.group_id

    # ---- files to the whole group ----
    def _can_send_files(self) -> tuple:
        return True, ""

    def pick_and_send_file(self):
        paths, _ = QFileDialog.getOpenFileNames(self, f"Send file(s) to {self.group_name}", os.path.expanduser("~"))
        if paths:
            self.send_paths(paths)

    def send_paths(self, paths: list):
        files = [p for p in paths if os.path.isfile(p)]
        if files:
            threading.Thread(target=self.engine.send_group_files, args=(self.group_id, files), daemon=True).start()

    def _open_received_folder(self):
        reveal_in_file_manager(self.engine.receive_dir)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.send_paths(paths)
            e.acceptProposedAction()

    # ---- @mentions: typing "@" offers the members; Up/Down/Tab/Enter pick, Esc closes ----
    def _init_mentions(self):
        self.mention_list = QListWidget(self)
        self.mention_list.setObjectName("MentionList")
        self.mention_list.setFocusPolicy(Qt.NoFocus)
        self.mention_list.setMaximumHeight(150)
        self.mention_list.itemClicked.connect(self._mention_clicked)
        self.mention_list.hide()
        self.input.key_hook = self._mention_key
        self.input.textChanged.connect(self._update_mentions)
        self.input.cursorPositionChanged.connect(self._update_mentions)

    def _mention_token(self):
        """(index of the "@", typed prefix) at the cursor, or None."""
        pos = self.input.textCursor().position()
        before = self.input.toPlainText()[:pos]
        m = re.search(r"(?:^|\s)@([^\s@]*)$", before)
        return (m.start(1) - 1, m.group(1)) if m else None

    def _mention_candidates(self, prefix: str) -> list:
        q = prefix.casefold()
        out = []
        for m in sorted(self.members):
            if m == self.engine.my_name:
                continue
            label = self.engine.display_name(m)
            if not q or m.casefold().startswith(q) or label.casefold().startswith(q) or q in m.casefold():
                out.append(m)
        return out[:6]

    def _update_mentions(self):
        tok = self._mention_token()
        names = self._mention_candidates(tok[1]) if tok else []
        if not names:
            self.mention_list.hide()
            return
        self.mention_list.clear()
        for n in names:
            it = QListWidgetItem(self.engine.display_name(n))
            it.setData(Qt.UserRole, n)
            self.mention_list.addItem(it)
        self.mention_list.setCurrentRow(0)
        h = min(150, 26 * len(names) + 8)
        top_left = self.input.mapTo(self, self.input.rect().topLeft())
        self.mention_list.setGeometry(top_left.x(), top_left.y() - h - 6, min(240, self.width() - 24), h)
        self.mention_list.raise_()
        self.mention_list.show()

    def _mention_key(self, e) -> bool:
        if not self.mention_list.isVisible():
            return False
        k = e.key()
        row = self.mention_list.currentRow()
        if k == Qt.Key_Down:
            self.mention_list.setCurrentRow(min(row + 1, self.mention_list.count() - 1))
            return True
        if k == Qt.Key_Up:
            self.mention_list.setCurrentRow(max(row - 1, 0))
            return True
        if k in (Qt.Key_Tab, Qt.Key_Return, Qt.Key_Enter):
            it = self.mention_list.currentItem()
            if it:
                self._insert_mention(it.data(Qt.UserRole))
            return True
        if k == Qt.Key_Escape:
            self.mention_list.hide()
            return True
        return False

    def _mention_clicked(self, item):
        self._insert_mention(item.data(Qt.UserRole))
        self.input.setFocus()

    def _insert_mention(self, name: str):
        tok = self._mention_token()
        if not tok:
            return
        start, _prefix = tok
        cur = self.input.textCursor()
        cur.setPosition(start, cur.MoveAnchor)
        cur.setPosition(self.input.textCursor().position(), cur.KeepAnchor)
        cur.insertText(f"@{name} ")
        self.input.setTextCursor(cur)
        self.mention_list.hide()

    def _do_send(self, text: str, reply_ref):
        if self.engine.queue_group_text(self.group_id, text, reply_ref):
            self.render_messages()
            threading.Thread(target=self.engine.flush_group, args=(self.group_id,), daemon=True).start()

    def _need_admin(self) -> bool:
        if self._is_admin():
            return False
        QMessageBox.information(self, "Admins only", "Only group admins can do that.")
        return True

    def on_rename(self):
        if self._need_admin():
            return
        box = QInputDialog(self)
        box.setWindowTitle("Rename group")
        box.setLabelText("New group name:")
        box.setTextValue(self.group_name)
        box.setTextEchoMode(QLineEdit.Normal)
        while box.exec_():
            ok, why = self.engine.rename_group(self.group_id, box.textValue())
            if ok:
                self.render_messages()
                return
            QMessageBox.information(self, "Rename group", why)
            box.setTextValue(box.textValue())

    def on_group_photo(self):
        if self._need_admin():
            return
        from PyQt5.QtWidgets import QFileDialog

        from anvegis.config.settings import get_settings
        from anvegis.gui.avatars import AvatarError, avatar_b64_from_file

        menu = QMenu(self)
        a_new = menu.addAction("Choose a photo...")
        if (self.engine.groups.get(self.group_id) or {}).get("icon"):
            menu.addAction("Remove photo")  # anything but "Choose" clears it
        chosen = menu.exec_(self.sender().mapToGlobal(self.sender().rect().bottomLeft()))
        if chosen is None:
            return
        b64 = ""
        if chosen == a_new:
            path, _ = QFileDialog.getOpenFileName(
                self, "Choose a group photo", "", "Pictures (*.png *.jpg *.jpeg)"
            )
            if not path:
                return
            try:
                b64 = avatar_b64_from_file(path, get_settings().limits.avatar_max_bytes)
            except AvatarError as e:
                QMessageBox.warning(self, "Group photo", str(e))
                return
        ok, why = self.engine.set_group_icon(self.group_id, b64)
        if not ok:
            QMessageBox.information(self, "Group photo", why)
        self.render_messages()

    def on_manage_admins(self):
        if self._need_admin():
            return
        rec = self.engine.groups.get(self.group_id) or {}
        admins = set(rec.get("admins", []))
        owner = rec.get("owner")
        menu = QMenu(self)
        a_make = menu.addAction("Make admin...")
        a_drop = menu.addAction("Remove admin...")
        chosen = menu.exec_(self.sender().mapToGlobal(self.sender().rect().bottomLeft()))
        if chosen == a_make:
            cands = [m for m in self.members if m not in admins]
            verb, make = "Make admin", True
        elif chosen == a_drop:
            cands = [m for m in admins if m != self.engine.my_name and m != owner]
            verb, make = "Remove admin", False
        else:
            return
        if not cands:
            QMessageBox.information(
                self, verb, "Everybody is already an admin." if make else "There is no other admin you can change."
            )
            return
        dlg = CreateGroupDialog(sorted(cands), self, title=verb, fixed_name=self.group_name, verb=verb)
        if dlg.exec_():
            for n in dlg.selected_members:
                threading.Thread(target=self.engine.set_group_admin, args=(self.group_id, n, make), daemon=True).start()

    def on_add_member(self):
        if self._need_admin():
            return
        names = list(self.engine.buddy_snapshot().keys())
        candidates = [n for n in names if n not in self.members]
        if not candidates:
            QMessageBox.information(self, "Add member", "Everyone you know is already in this group.")
            return
        dlg = CreateGroupDialog(candidates, self, title="Add Member", fixed_name=self.group_name)
        if dlg.exec_():
            for n in dlg.selected_members:
                threading.Thread(target=self.engine.add_group_member, args=(self.group_id, n), daemon=True).start()

    def on_remove_member(self):
        if self._need_admin():
            return
        candidates = [m for m in self.members if m != self.engine.my_name]
        if not candidates:
            QMessageBox.information(self, "Remove member", "There is nobody else in this group.")
            return
        dlg = CreateGroupDialog(candidates, self, title="Remove Member", fixed_name=self.group_name, remove=True)
        if dlg.exec_():
            for n in dlg.selected_members:
                threading.Thread(target=self.engine.remove_group_member, args=(self.group_id, n), daemon=True).start()

    def on_leave_group(self):
        r = QMessageBox.question(
            self, "Leave group", f"Leave '{self.group_name}'? The other members will be told that you left."
        )
        if r == QMessageBox.Yes:
            self.engine.leave_group(self.group_id)
            self.left_group.emit(self.group_id)
