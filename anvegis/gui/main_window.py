"""The main (contacts / chats / groups) window, system tray and event wiring."""

from __future__ import annotations

import functools
import html
import threading
import time

from PyQt5.QtCore import QSize, Qt, QTimer
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QShortcut,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from anvegis.config.settings import get_settings
from anvegis.domain.ids import group_history_key
from anvegis.domain.fingerprint import IDENTITY_TAG_CHARS
from anvegis.domain.mentions import mentions_name
from anvegis.domain.message_state import message_state
from anvegis.domain.voice import looks_like_voice_name
from anvegis.engine import Engine
from anvegis.gui import formatting, theme
from anvegis.gui.constants import MAIN_WINDOW_HEIGHT, MAIN_WINDOW_WIDTH
from anvegis.gui.dialogs.create_group import CreateGroupDialog
from anvegis.gui.dialogs.profile import ProfileDialog
from anvegis.gui.dialogs.search_dialog import SearchDialog
from anvegis.gui.dialogs.settings import SettingsDialog
from anvegis.gui.dialogs.starred_dialog import StarredDialog
from anvegis.gui.icons import (
    IconButton,
    icon,
    icon_pixmap,
    make_app_icon,
    make_badge,
    make_logo_pixmap,
    make_wordmark,
    tick_pixmap,
)
from anvegis.gui.notifications import DND_CHOICES, NotificationMixin
from anvegis.gui.transfer_events import TransferEventsMixin
from anvegis.gui.widgets.buddy_list import BuddyList
from anvegis.gui.widgets.common import (
    CallbackFrame,
    ClickableBadgeHolder,
    NavButton,
    PlainLabel,
    status_dot,
    unread_for,
)
from anvegis.gui.windows.base import MUTE_CHOICES
from anvegis.gui.windows.chat_window import ChatWindow
from anvegis.gui.windows.group_window import GroupWindow

PREVIEW_MAX_CHARS = 60  # chat-list preview length



def _tag_of(fp: str) -> str:
    """The identity tag is the start of a fingerprint (see ``identity_tag``)."""
    digits = "".join(ch for ch in fp if ch in "0123456789ABCDEF")
    return digits[:IDENTITY_TAG_CHARS] if len(digits) >= IDENTITY_TAG_CHARS else "?"

class MainWindow(NotificationMixin, TransferEventsMixin, QMainWindow):
    def __init__(self, engine: Engine, bridge, config, startup_errors=None):
        super().__init__()
        self.engine = engine
        self._ui = get_settings().ui
        self.bridge = bridge
        self.config = config
        self._startup_errors = startup_errors or []
        self._quitting = False
        self._tray_hint_shown = False
        self._locked = False  # the 'Lock now' screen is up: no window may show, notifications hide their text

        self.setWindowTitle(f"Anvegis - {engine.my_name}")
        self.setWindowIcon(make_app_icon())
        self.resize(MAIN_WINDOW_WIDTH, MAIN_WINDOW_HEIGHT)
        self.setMinimumSize(280, 440)

        self.chat_windows = {}  # name -> ChatWindow
        self.group_windows = {}  # group_id -> GroupWindow
        self._typing_dm = {}  # name -> expiry time (peer is typing to us)
        self._chat_count = 0
        self._chats_sig = None
        self._buddy_refresh_pending = False
        self._chats_refresh_pending = False
        self._group_ids = []
        self._known_group_ids = set(engine.groups.list_all().keys())
        self._unread = {}  # ("dm", name) / ("group", id) -> count
        self._mentions = set()  # group ids with an unread @mention of me
        self._groups_sig = None  # what the Groups tab currently shows (it is only rebuilt when this changes)
        self._online_count = 0
        self._last_notify_target = None

        self._build_ui()
        self._build_tray()
        self._update_dnd_button()
        self._wire_bridge()
        theme.register(self)

        self.refresh_group_list()
        self.refresh_buddy_list()
        self._refresh_header()
        self._restore_status_default()

        self._buddy_timer = QTimer(self)
        self._buddy_timer.timeout.connect(self._periodic_refresh)
        self._buddy_timer.start(self._ui.ui_tick_ms)

        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._restore_status_default)

        if self._startup_errors:
            QTimer.singleShot(self._ui.startup_dialog_delay_ms, self._show_startup_errors)
        elif getattr(self.engine, "port_notes", None):  # a busy port was swapped for a free one: just say so
            QTimer.singleShot(
                self._ui.startup_dialog_delay_ms,
                functools.partial(self._flash_status, "Port was busy - " + "; ".join(self.engine.port_notes)),
            )

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- header: logo + wordmark + settings ----
        header = QFrame()
        header.setObjectName("HeaderBar")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(14, 10, 10, 10)
        hl.setSpacing(8)
        self.logo_lbl = QLabel()
        hl.addWidget(self.logo_lbl)
        self.wordmark_lbl = QLabel()
        hl.addWidget(self.wordmark_lbl)
        hl.addStretch(1)
        self.star_btn = IconButton("star", "Starred messages", 22)
        self.star_btn.clicked.connect(self.open_starred)
        hl.addWidget(self.star_btn)
        self.search_btn = IconButton("search", "Search all messages  (Ctrl+Shift+F)", 22)
        self.search_btn.clicked.connect(self.open_message_search)
        hl.addWidget(self.search_btn)
        self.dnd_btn = IconButton("bell", "Do not disturb", 22)
        self.dnd_btn.clicked.connect(self._dnd_menu)
        hl.addWidget(self.dnd_btn)
        self.settings_btn = IconButton("settings", "Settings", 22)
        self.settings_btn.clicked.connect(self.open_settings)
        hl.addWidget(self.settings_btn)
        QShortcut(QKeySequence("Ctrl+Shift+F"), self, activated=self.open_message_search)
        QShortcut(QKeySequence("Ctrl+L"), self, activated=self.lock_now)
        root.addWidget(header)
        line = QFrame()
        line.setObjectName("GradLine")
        root.addWidget(line)

        # ---- body ----
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(8, 8, 8, 8)
        bl.setSpacing(6)
        root.addWidget(body, 1)

        card = CallbackFrame(self.open_settings)
        card.setObjectName("ProfileCard")
        cl = QHBoxLayout(card)
        cl.setContentsMargins(10, 8, 12, 8)
        cl.setSpacing(10)
        self.badge_holder = ClickableBadgeHolder(self.open_settings)
        cl.addWidget(self.badge_holder)
        col = QVBoxLayout()
        col.setSpacing(1)
        self.name_lbl = QLabel(self.engine.my_name)
        self.name_lbl.setObjectName("Title")
        col.addWidget(self.name_lbl)
        srow = QHBoxLayout()
        srow.setSpacing(6)
        self.status_dot_holder = QHBoxLayout()
        srow.addLayout(self.status_dot_holder)
        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("Muted")
        srow.addWidget(self.status_lbl)
        srow.addStretch(1)
        col.addLayout(srow)
        cl.addLayout(col, 1)
        hint = QLabel("Edit")
        hint.setObjectName("Muted")
        cl.addWidget(hint)
        bl.addWidget(card)

        search = QFrame()
        search.setObjectName("SearchBox")
        sl = QHBoxLayout(search)
        sl.setContentsMargins(8, 2, 8, 2)
        sl.setSpacing(4)
        s_icon = QLabel()
        s_icon.setPixmap(icon("search", theme.COLORS["muted_fg"], 16).pixmap(16, 16))
        self._search_icon = s_icon
        sl.addWidget(s_icon)
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("Flat")
        self.search_edit.setPlaceholderText("Search users")
        self.search_edit.setClearButtonEnabled(True)
        sl.addWidget(self.search_edit, 1)
        bl.addWidget(search)

        self.stack = QStackedWidget()
        bl.addWidget(self.stack, 1)

        # People
        people = QWidget()
        pl = QVBoxLayout(people)
        pl.setContentsMargins(0, 0, 0, 0)
        ph = QHBoxLayout()
        lbl = QLabel("ON THE LAN")
        lbl.setObjectName("Section")
        ph.addWidget(lbl)
        ph.addStretch(1)
        self.buddy_count_lbl = QLabel("")
        self.buddy_count_lbl.setObjectName("Hint")
        ph.addWidget(self.buddy_count_lbl)
        pl.addLayout(ph)
        self.buddy_list = BuddyList()
        self.buddy_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.buddy_list.clicked_name.connect(self.open_chat_with)
        self.buddy_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.buddy_list.customContextMenuRequested.connect(self._buddy_context_menu)
        pl.addWidget(self.buddy_list, 1)
        self.empty_box = QWidget()
        el = QVBoxLayout(self.empty_box)
        el.addStretch(1)
        self.empty_icon = QLabel()
        self.empty_icon.setAlignment(Qt.AlignCenter)
        el.addWidget(self.empty_icon)
        et = QLabel(
            "No one found yet.\nWaiting for people on your network...\n"
            "Behind another router?\nAdd their network in Settings > Network."
        )
        et.setWordWrap(True)
        et.setObjectName("Empty")
        et.setAlignment(Qt.AlignCenter)
        el.addWidget(et)
        el.addStretch(2)
        pl.addWidget(self.empty_box, 1)
        self.search_edit.textChanged.connect(self.buddy_list.set_filter)
        self.stack.addWidget(people)

        # Chats
        chats = QWidget()
        cl = QVBoxLayout(chats)
        cl.setContentsMargins(0, 0, 0, 0)
        l2 = QLabel("CHATS")
        l2.setObjectName("Section")
        cl.addWidget(l2)
        self.chats_list = QListWidget()
        self.chats_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.chats_list.setFocusPolicy(Qt.NoFocus)
        self.chats_list.itemClicked.connect(self._on_chats_item)
        self.chats_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.chats_list.customContextMenuRequested.connect(self._chats_context_menu)
        cl.addWidget(self.chats_list, 1)
        self.stack.addWidget(chats)

        # Groups
        groups = QWidget()
        gl = QVBoxLayout(groups)
        gl.setContentsMargins(0, 0, 0, 0)
        l3 = QLabel("MY GROUPS")
        l3.setObjectName("Section")
        gl.addWidget(l3)
        self.group_list = QListWidget()
        self.group_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.group_list.setFocusPolicy(Qt.NoFocus)
        self.group_list.itemClicked.connect(self._on_group_item)
        self.group_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.group_list.customContextMenuRequested.connect(self._group_context_menu)
        gl.addWidget(self.group_list, 1)
        cg = QPushButton("Create group...")
        cg.clicked.connect(self.on_create_group)
        gl.addWidget(cg)
        self.stack.addWidget(groups)

        # ---- bottom nav ----
        nav = QFrame()
        nav.setObjectName("NavBar")
        nl = QHBoxLayout(nav)
        nl.setContentsMargins(4, 3, 4, 3)
        nl.setSpacing(2)
        self._nav_group = QButtonGroup(self)
        self._nav_buttons = {}
        for i, (key, ic, label) in enumerate(
            (("people", "people", "Contacts"), ("chats", "chat", "Chats"), ("groups", "group", "Groups"))
        ):
            b = NavButton()
            b.setObjectName("Nav")
            b.setCheckable(True)
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setIconSize(QSize(20, 20))
            b.setCursor(Qt.PointingHandCursor)
            b.setSizePolicy(b.sizePolicy().horizontalPolicy(), b.sizePolicy().verticalPolicy())
            b.setMinimumHeight(44)
            self._nav_group.addButton(b, i)
            nl.addWidget(b, 1)
            self._nav_buttons[key] = (b, ic, label)
        self._nav_group.buttonClicked[int].connect(self._on_nav_clicked)
        self._nav_group.buttonToggled.connect(self._on_nav_toggled)
        self._nav_buttons["people"][0].setChecked(True)
        bl.addWidget(nav)
        self._refresh_nav()

        # ---- status bar ----
        sb = QFrame()
        sb.setObjectName("StatusBar")
        sbl = QHBoxLayout(sb)
        sbl.setContentsMargins(8, 3, 8, 3)
        self.status_bar_lbl = QLabel("")
        self.status_bar_lbl.setTextFormat(Qt.PlainText)  # text from the network must never be read as HTML
        self.status_bar_lbl.setWordWrap(True)
        sbl.addWidget(self.status_bar_lbl)
        root.addWidget(sb)

    def _build_tray(self):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(make_app_icon(64), self)
        self.tray.setToolTip(f"Anvegis - {self.engine.my_name}")
        menu = QMenu()
        a_open = QAction("Open Anvegis", self)
        a_open.triggered.connect(self._show_main)
        a_set = QAction("Settings...", self)
        a_set.triggered.connect(self.open_settings)
        a_quit = QAction("Quit", self)
        a_quit.triggered.connect(self.quit_app)
        a_lock = QAction("Lock now", self)
        a_lock.triggered.connect(self.lock_now)
        menu.addAction(a_open)
        menu.addAction(a_set)
        menu.addAction(a_lock)
        dnd = menu.addMenu("Do not disturb")
        for label, secs in DND_CHOICES:
            a = dnd.addAction(label)
            a.triggered.connect(functools.partial(self.set_dnd, secs))
        dnd.addSeparator()
        dnd.addAction("Turn off").triggered.connect(functools.partial(self.set_dnd, 0))
        menu.addSeparator()
        menu.addAction(a_quit)
        self._tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.messageClicked.connect(self._on_notification_clicked)
        self.tray.show()

    def _wire_bridge(self):
        b = self.bridge
        b.buddy_updated.connect(self._schedule_buddy_refresh)  # coalesced (many events -> 1 redraw)
        b.chat_message.connect(self.on_chat_message)
        b.chat_closed.connect(self._on_link_closed)
        b.render_needed.connect(self.on_render_needed)
        b.receipt_updated.connect(self.on_receipt_updated)
        b.typing.connect(self.on_typing)
        b.profile_updated.connect(self.on_profile_updated)
        b.file_incoming.connect(self.on_file_incoming)
        b.file_offer.connect(self.on_file_offer)
        b.file_progress.connect(self.on_file_progress)
        b.file_chunks.connect(self.on_file_chunks)
        b.file_done.connect(self.on_file_done)
        b.file_integrity.connect(self.on_file_integrity)
        b.file_failed.connect(self.on_file_failed)
        b.error.connect(self.on_error)
        b.security_alert.connect(self.on_security_alert)
        b.key_changed.connect(self.on_key_changed)
        b.group_invited.connect(self.on_group_invited)
        b.group_message.connect(self.on_group_message)
        b.reaction_received.connect(self.on_reaction_received)
        b.group_render_needed.connect(self.on_group_render_needed)

    # ------------------------------------------------------------------
    # header / theme / nav
    # ------------------------------------------------------------------
    def retheme(self):
        self._search_icon.setPixmap(icon("search", theme.COLORS["muted_fg"], 16).pixmap(16, 16))
        self._refresh_header()
        self._refresh_nav()
        self.refresh_group_list()
        self._chats_sig = None
        self._refresh_chats_list()
        self._schedule_buddy_refresh()

    def _refresh_header(self):
        self.logo_lbl.setPixmap(make_logo_pixmap(30))
        self.wordmark_lbl.setPixmap(make_wordmark(24))
        self.empty_icon.setPixmap(icon("spark", theme.COLORS["accent_hover"], 40).pixmap(40, 40))
        self.badge_holder.set_widget(
            make_badge(self.engine.my_name, 40, avatar=self.engine.my_profile.get("avatar"), viewable=True)
        )
        while self.status_dot_holder.count():
            it = self.status_dot_holder.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.status_dot_holder.addWidget(status_dot(theme.status_color(self.engine.my_status_emoji), 10))
        self.status_lbl.setText(self.engine.my_status_text)
        self.name_lbl.setText(self.config["full_name"] or self.engine.my_name)

    def _refresh_nav(self):
        counts = {"people": self._online_count, "chats": self._chat_count, "groups": len(self._group_ids)}
        dm_unread = sum(c for (k, n), c in self._unread.items() if k == "dm" and not self.is_muted(k, n))
        grp_unread = sum(c for (k, n), c in self._unread.items() if k == "group" and not self.is_muted(k, n))
        unread = {"people": dm_unread, "chats": dm_unread + grp_unread, "groups": grp_unread}
        for key, (btn, ic, label) in self._nav_buttons.items():
            n = counts[key]
            btn.setText(f"{label}  {n}" if n else label)
            btn.set_unread(unread[key])
            col = theme.COLORS["accent_hover"] if btn.isChecked() else theme.COLORS["muted_fg"]
            btn.setIcon(icon(ic, col, 20))

    def _periodic_refresh(self):
        self._prune_expired_mutes()
        self.is_dnd()  # lets an ended Do not disturb switch itself off
        self.refresh_buddy_list()
        self._update_default_status_if_idle()

    # ------------------------------------------------------------------
    # status bar
    # ------------------------------------------------------------------
    def _default_status_text(self) -> str:
        e = self.engine
        up = e.listening()
        if not (up["chat"] and up["file"]):
            return "\u26a0 Not listening - port already in use. Others can't find you. Fix: Settings \u2192 Network"
        return f"{e.my_name}  \u00b7  IP {e.local_ip}  \u00b7  chat port {e.chat_port}  \u00b7  file port {e.file_port}"

    def _restore_status_default(self):
        self._transient_status = False
        self.status_bar_lbl.setText(self._default_status_text())

    def _update_default_status_if_idle(self):
        if not getattr(self, "_transient_status", False):
            self.status_bar_lbl.setText(self._default_status_text())

    def _flash_status(self, text: str, ms: int | None = None):
        self._transient_status = True
        self.status_bar_lbl.setText(text)
        self._status_timer.start(ms if ms is not None else self._ui.status_flash_ms)

    def on_error(self, message: str):
        self._flash_status(message)

    def on_security_alert(self, message: str):
        self._flash_status(f"[!] {message}", self._ui.alert_flash_ms)
        self._notify("Anvegis - Security Alert", message)

    def on_key_changed(self, name: str, old_fp: str, new_fp: str):
        """A contact presented a different ML-DSA identity key than the one we pinned."""
        shown = self.engine.display_name(name)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Security warning - identity key changed")
        box.setTextFormat(Qt.PlainText)  # `name` comes from the network: it must never be read as HTML
        box.setText(f"\u201c{shown}\u201d is presenting a DIFFERENT security key than before.")
        box.setInformativeText(
            f"Previously trusted fingerprint (#{_tag_of(old_fp)}):\n    {old_fp}\n\n"
            f"New fingerprint (#{_tag_of(new_fp)}):\n    {new_fp}\n\n"
            "The connection was REFUSED. This can mean someone is impersonating them, that a DIFFERENT "
            f"person is using the name \u201c{shown}\u201d, or that {shown} reinstalled Anvegis / lost their key. "
            f"It can also mean the OLD key was the impostor (whoever connects first keeps the name). "
            f"Ask {shown} (in person or by phone) to read you the fingerprint from their Settings, and only "
            "trust the new key if it matches. If you trust it, a marker is added to the chat: messages above "
            "it came from the old key, messages below from the new one."
        )
        review = box.addButton("Review in profile", QMessageBox.AcceptRole)
        box.addButton("Close", QMessageBox.RejectRole)
        box.exec_()
        if box.clickedButton() is review:
            self.show_profile(name)

    def _show_startup_errors(self):
        QMessageBox.warning(
            self,
            "Port problem",
            "Anvegis could not start listening on:\n\n  \u2022 "
            + "\n  \u2022 ".join(self._startup_errors)
            + "\n\nAnother program (or another Anvegis window) is probably using that port. "
            "Choose different ports in Settings \u2192 Network.",
        )
        self.open_settings(tab=1)

    # ------------------------------------------------------------------
    # settings / profile
    # ------------------------------------------------------------------
    def open_message_search(self):
        dlg = SearchDialog(self.engine, self)
        dlg.chosen.connect(self.open_message)
        dlg.exec_()

    def open_message(self, kind: str, conv: str, mid: str):
        """Open a chat / group and jump to one message (from 'search all messages')."""
        if kind == "group":
            self.open_group_window(conv, focus=True)
            w = self.group_windows.get(conv)
        else:
            self.ensure_chat_window(conv, focus=True)
            w = self.chat_windows.get(conv)
        if w:
            QTimer.singleShot(120, functools.partial(w.jump_to_message, mid))

    def restart_app(self):
        """Quit cleanly, then start Anvegis again (used after staging a backup restore)."""
        import atexit
        import subprocess
        import sys

        argv = list(getattr(sys, "orig_argv", None) or [sys.executable, *sys.argv])

        def _relaunch():  # runs at interpreter exit, i.e. AFTER the engine has flushed and stopped
            try:
                subprocess.Popen(argv, close_fds=True)
            except OSError:
                pass

        atexit.register(_relaunch)
        self.quit_app()

    def open_settings(self, tab: int = 0):
        if not isinstance(tab, int):
            tab = 0
        self._show_main()
        dlg = SettingsDialog(self.engine, self.config, self, start_tab=tab)
        if dlg.exec_():
            self._refresh_header()
            self._restore_status_default()

    def _buddy_context_menu(self, pos):
        item = self.buddy_list.itemAt(pos)
        if not item:
            return
        name = item.data(Qt.UserRole)
        m = QMenu(self)
        a_chat = m.addAction("Open chat")
        a_prof = m.addAction("View profile / fingerprint")
        mute = self._add_mute_actions(m, "dm", name)
        m.addSeparator()
        a_block = m.addAction("Unblock" if self.engine.is_blocked(name) else "Block")
        a_remove = None
        if not self.engine.is_online(name):
            a_remove = m.addAction("Remove contact")
        chosen = m.exec_(self.buddy_list.viewport().mapToGlobal(pos))
        if chosen == a_chat:
            self.open_chat_with(name)
        elif chosen == a_prof:
            self.show_profile(name)
        elif chosen in mute:
            self.set_mute("dm", name, mute[chosen])
        elif chosen == a_block:
            self._block_toggle(name)
        elif a_remove is not None and chosen == a_remove:
            self._remove_contact(name)

    def _remove_contact(self, name: str):
        shown = self.engine.display_name(name)
        r = QMessageBox.question(
            self,
            "Remove contact",
            f"Remove {shown} from your list?\n\nThis only works for a contact who is offline, has no messages and is "
            "in none of your groups (for example an old duplicate after somebody lost their key). If they show up "
            "on the network again they will appear again.",
        )
        if r != QMessageBox.Yes:
            return
        ok, why = self.engine.remove_contact(name)
        if not ok:
            QMessageBox.information(self, "Cannot remove", why)
        else:
            self._schedule_buddy_refresh()

    def _block_toggle(self, name: str):
        if self.engine.is_blocked(name):
            self.set_blocked(name, False)
            return
        r = QMessageBox.question(
            self,
            "Block " + self.engine.display_name(name),
            f"Block {self.engine.display_name(name)}?\n\nThey will no longer be able to connect to you: nothing they send (messages, "
            "files, group messages) reaches you, and nothing you write reaches them. You can unblock any time.",
        )
        if r == QMessageBox.Yes:
            self.set_blocked(name, True)

    def _chats_context_menu(self, pos):
        item = self.chats_list.itemAt(pos)
        if not item:
            return
        kind, key = item.data(Qt.UserRole)
        self._list_menu(self.chats_list, pos, kind, key)

    def _group_context_menu(self, pos):
        item = self.group_list.itemAt(pos)
        if item:
            self._list_menu(self.group_list, pos, "group", item.data(Qt.UserRole))

    def _list_menu(self, widget, pos, kind: str, key: str):
        m = QMenu(self)
        a_open = m.addAction("Open")
        mute = self._add_mute_actions(m, kind, key)
        chosen = m.exec_(widget.viewport().mapToGlobal(pos))
        if chosen == a_open:
            self.open_chat_with(key) if kind == "dm" else self.open_group_window(key, focus=True)
        elif chosen in mute:
            self.set_mute(kind, key, mute[chosen])

    def show_profile(self, name: str):
        ProfileDialog(
            name, self.engine.get_buddy(name), self.engine.peer_profile(name), self, engine=self.engine
        ).exec_()

    # ------------------------------------------------------------------
    # buddy list (event driven + coalesced; presence is real-time)
    # ------------------------------------------------------------------
    def _schedule_buddy_refresh(self):
        if not self._buddy_refresh_pending:
            self._buddy_refresh_pending = True
            QTimer.singleShot(self._ui.buddy_refresh_debounce_ms, self._do_buddy_refresh)

    def _do_buddy_refresh(self):
        self._buddy_refresh_pending = False
        self.refresh_buddy_list()
        self.refresh_group_list()  # "N online" of every group follows presence live

    def _buddy_names(self, snapshot: dict) -> dict:
        """Name shown for every contact: the full name, with a check mark once their key is verified."""
        names = {}
        for n in snapshot:
            shown = self.engine.display_name(n)  # full name (account) #TAG
            names[n] = f"{shown}  \u2714" if self.engine.is_peer_verified(n) else shown
        return names

    def _buddy_last_messages(self, snapshot: dict) -> dict:
        """Preview, time and tick state of the latest message of every contact (for the list rows)."""
        last = {}
        for n in snapshot:
            e = self.engine.history.last_entry(n)
            if not e:
                continue
            state = message_state(e, [n]) if e["sender"] == self.engine.my_name else None
            last[n] = {
                "text": self._preview(e),
                "ts": e["ts"],
                "state": state,
                "sig": (e["id"], e["text"], state, bool(e.get("deleted"))),
            }
        return last

    def _update_buddy_summary(self, ordered: list):
        """Online counter next to the list title, and the empty-list hint."""
        online_n = sum(1 for _, i in ordered if i.get("online", False))
        self.buddy_count_lbl.setText(f"{online_n}/{len(ordered)}" if ordered else "")
        self.buddy_list.setVisible(bool(ordered))
        self.empty_box.setVisible(not ordered)
        self._online_count = online_n

    def refresh_buddy_list(self):
        snapshot = self.engine.buddy_snapshot()
        now = time.time()
        self._typing_dm = {n: t for n, t in self._typing_dm.items() if t > now}
        names = self._buddy_names(snapshot)
        ordered = sorted(
            snapshot.items(), key=lambda kv: (not kv[1].get("online", False), (names[kv[0]] or kv[0]).lower())
        )
        unread = {n: c for (k, n), c in self._unread.items() if k == "dm"}
        muted = {n for n in snapshot if self.is_muted("dm", n)}
        avatars = {n: (self.engine.peer_profiles.get(n) or {}).get("avatar") for n in snapshot}
        blocked = {n for n in snapshot if self.engine.is_blocked(n)}
        drafts = {n: d for n in snapshot if (d := self.draft_for("dm", n))}
        self.buddy_list.update_buddies(
            ordered,
            unread,
            set(self._typing_dm),
            names,
            muted,
            self._buddy_last_messages(snapshot),
            avatars,
            blocked,
            drafts,
        )
        self._update_buddy_summary(ordered)
        for name, w in self.chat_windows.items():
            w.set_presence(snapshot.get(name, {}))
        for gw in self.group_windows.values():
            gw.refresh_presence()
        self._refresh_chats_list()

    # ------------------------------------------------------------------
    # block
    # ------------------------------------------------------------------
    def set_blocked(self, name: str, blocked: bool):
        names = set(self.config["blocked"])
        names.add(name) if blocked else names.discard(name)
        self.config["blocked"] = sorted(names)
        self.config.save()
        self.engine.set_blocked(name, blocked)
        w = self.chat_windows.get(name)
        if w:
            w.update_blocked()
        self._schedule_buddy_refresh()

    # ------------------------------------------------------------------
    # drafts (the unsent text of a chat)
    # ------------------------------------------------------------------
    def draft_for(self, kind: str, key: str) -> str:
        return self.config["drafts"].get(f"{kind}:{key}", "")

    def set_draft(self, kind: str, key: str, text: str):
        drafts = self.config["drafts"]
        k = f"{kind}:{key}"
        if text.strip():
            drafts[k] = text[:2000]
        elif k in drafts:
            drafts.pop(k)
        else:
            return
        self.config.save()
        self._chats_sig = None
        self._groups_sig = None
        self.buddy_list._sig = None
        self._schedule_chats_refresh()
        self._schedule_buddy_refresh()
        self.refresh_group_list()

    def _hook_window_draft(self, w, kind: str, key: str):
        w.draft_changed.connect(functools.partial(self.set_draft, kind, key))
        w.restore_draft(self.draft_for(kind, key))

    def _draft_label(self, text: str) -> QLabel:
        lbl = QLabel(
            f"<span style='color:{theme.COLORS['danger']}'>Draft:</span> "
            + html.escape(text.replace("\n", " ")[:PREVIEW_MAX_CHARS])
        )
        lbl.setTextFormat(Qt.RichText)
        lbl.setObjectName("Muted")
        lbl.setStyleSheet("font-size: 8.5pt;")
        return lbl

    def open_starred(self):
        dlg = StarredDialog(self.engine, self)
        dlg.chosen.connect(self.open_message)
        dlg.exec_()

    def _hook_window_style(self, w, kind: str, key: str):
        w.style_state = lambda: dict(self.config["chat_style"].get(f"{kind}:{key}") or {})
        w.style_chosen.connect(functools.partial(self.set_chat_style, kind, key))
        w.apply_style()

    def set_chat_style(self, kind: str, key: str, style):
        """Save this chat's wallpaper / bubble colour (an empty dict = back to normal) and show it."""
        styles = self.config["chat_style"]
        if style:
            styles[f"{kind}:{key}"] = dict(style)
        else:
            styles.pop(f"{kind}:{key}", None)
        self.config.save()
        w = self.chat_windows.get(key) if kind == "dm" else self.group_windows.get(key)
        if w:
            w.apply_style()

    def _hook_window_mute(self, w, kind: str, key: str):
        w.mute_state = functools.partial(self.is_muted, kind, key)
        w.mute_chosen.connect(functools.partial(self.set_mute, kind, key))
        w.update_mute_icon()

    def _add_mute_actions(self, menu, kind: str, key: str) -> dict:
        actions = {}
        if self.is_muted(kind, key):
            actions[menu.addAction("Unmute notifications")] = 0
        else:
            sub = menu.addMenu("Mute notifications")
            for label, secs in MUTE_CHOICES:
                actions[sub.addAction(label if secs > 0 else "Always")] = secs
        return actions

    # ------------------------------------------------------------------
    # window helpers
    # ------------------------------------------------------------------
    def lock_now(self):
        """Hide every Anvegis window and ask for the PIN. The engine keeps running (messages still arrive
        and are stored encrypted); the PIN only gates the screen. The at-rest protection is the vault."""
        if self._locked:
            return
        if not self.engine.app_lock_enabled():
            QMessageBox.information(
                self, "App lock", "App lock is not turned on for this account.\n\nTurn it on in Settings > App lock."
            )
            return
        from anvegis.gui.dialogs.applock import UnlockDialog

        self._locked = True
        hidden = [w for w in QApplication.topLevelWidgets() if w.isVisible()]
        for w in hidden:
            w.hide()
        dlg = UnlockDialog(self.engine.vault, self.engine.my_name, mode="lock")
        ok = dlg.exec_()
        self._locked = False
        if not ok:  # "Quit Anvegis" (or too many wrong PINs)
            self.quit_app()
            return
        for w in hidden:
            if w is not dlg:
                w.show()

    def _show_main(self):
        if self._locked:
            return
        self._focus_window(self)

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self._show_main()

    # ------------------------------------------------------------------
    # chats section: every conversation with history, newest first (WhatsApp style)
    # ------------------------------------------------------------------
    def _schedule_chats_refresh(self):
        if not self._chats_refresh_pending:
            self._chats_refresh_pending = True
            QTimer.singleShot(self._ui.chats_refresh_debounce_ms, self._do_chats_refresh)

    def _do_chats_refresh(self):
        self._chats_refresh_pending = False
        self._refresh_chats_list()

    @staticmethod
    def _preview(e: dict) -> str:
        if e.get("deleted"):
            return "Message deleted"
        if e.get("kind") == "file":
            t = "Voice message" if looks_like_voice_name(e["text"]) else "File: " + e["text"]
        else:
            t = e["text"].replace("\n", " ")
        return t if len(t) <= PREVIEW_MAX_CHARS else t[: PREVIEW_MAX_CHARS - 1] + "\u2026"

    def _chat_items(self):
        items = []
        for name in self.engine.buddy_snapshot():
            e = self.engine.history.last_entry(name)
            if e:
                items.append(("dm", name, self.engine.trusted_title(name), e))
        for gid, g in self.engine.groups.list_all().items():
            e = self.engine.history.last_entry(group_history_key(gid))
            if e:
                items.append(("group", gid, g["name"], e))
        items.sort(key=lambda t: t[3]["ts"], reverse=True)
        return items

    def _refresh_chats_list(self):
        items = self._chat_items()
        me = self.engine.my_name
        data = []
        for kind, key, label, e in items:
            mine = e["sender"] == me
            if mine:
                rec = (
                    [key]
                    if kind == "dm"
                    else [m for m in (self.engine.groups.get(key) or {"members": []})["members"] if m != me]
                )
                state = message_state(e, rec)
            else:
                state = None
            typing = kind == "dm" and key in self._typing_dm
            data.append((kind, key, label, e["id"], e["ts"], state, self._unread.get((kind, key), 0), typing))
        sig = tuple(data)
        self._chat_count = len(items)
        if sig == self._chats_sig:
            return
        self._chats_sig = sig
        self._schedule_buddy_refresh()  # the Contacts rows show the last message too
        self.refresh_group_list()  # last message / time of the groups
        self.chats_list.clear()
        for (kind, key, label, e), d in zip(items, data, strict=True):
            row = self._chat_row(kind, key, label, e, d[5], d[6], d[7])
            it = QListWidgetItem()
            it.setData(Qt.UserRole, (kind, key))
            it.setSizeHint(row.sizeHint())
            self.chats_list.addItem(it)
            self.chats_list.setItemWidget(it, row)
        self._refresh_nav()

    def _chat_row(self, kind, key, label, e, state, unread, typing) -> QWidget:
        c = theme.COLORS
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(8, 7, 8, 7)
        lay.setSpacing(10)
        if kind == "group":
            photo = (self.engine.groups.get(key) or {}).get("icon")
        else:
            photo = (self.engine.peer_profiles.get(key) or {}).get("avatar")
        lay.addWidget(
            make_badge(
                label,
                42,
                group=(kind == "group"),
                seed=group_history_key(key) if kind == "group" else None,
                avatar=photo,
            )
        )
        col = QVBoxLayout()
        col.setSpacing(2)
        top = QHBoxLayout()
        n = PlainLabel(label)
        n.setStyleSheet("font-weight: bold;")
        top.addWidget(n)
        muted = self.is_muted(kind, key)
        if muted:
            top.addWidget(self._muted_icon())
        top.addStretch(1)
        tm = QLabel(formatting.format_list_time(e["ts"]))
        tm.setStyleSheet(f"font-size: 8pt; color: {c['highlight'] if unread else c['muted_fg']};")
        top.addWidget(tm)
        col.addLayout(top)
        bot = QHBoxLayout()
        bot.setSpacing(4)
        draft = self.draft_for(kind, key)
        if draft:
            bot.addWidget(self._draft_label(draft), 1)
        elif typing:
            pv = QLabel("typing\u2026")
            pv.setStyleSheet(f"font-size: 8.5pt; font-style: italic; color: {c['online']};")
            bot.addWidget(pv, 1)
        else:
            if state:
                tk = QLabel()
                tk.setPixmap(tick_pixmap(state, 14))
                bot.addWidget(tk)
            prefix = ""
            if kind == "group" and e["sender"] != self.engine.my_name and e["sender"] != "System":
                prefix = f"{e['sender']}: "
            pv = PlainLabel(prefix + self._preview(e))
            pv.setObjectName("Muted")
            pv.setStyleSheet("font-size: 8.5pt;")
            bot.addWidget(pv, 1)
        mention = kind == "group" and key in self._mentions
        if mention and unread:
            bot.addWidget(self._mention_mark())
        badge = unread_for(f"chats:{kind}:{key}", unread, muted and not mention)
        if badge:
            bot.addWidget(badge)
        col.addLayout(bot)
        lay.addLayout(col, 1)
        w.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        return w

    def _muted_icon(self) -> QLabel:
        lbl = QLabel()
        lbl.setPixmap(icon_pixmap("bell_off", theme.COLORS["muted_fg"], 13))
        lbl.setToolTip("Notifications muted")
        return lbl

    @staticmethod
    def _mention_mark() -> QLabel:
        lbl = QLabel("@")
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setFixedSize(20, 20)
        lbl.setToolTip("You were mentioned")
        lbl.setStyleSheet(
            f"background: {theme.COLORS['highlight']}; color: white; border-radius: 2px; font-weight: bold; font-size: 9pt;"
        )
        return lbl

    def _on_chats_item(self, item):
        kind, key = item.data(Qt.UserRole)
        if kind == "group":
            self.open_group_window(key, focus=True)
        else:
            self.open_chat_with(key)
        self.chats_list.clearSelection()

    # ------------------------------------------------------------------
    # 1:1 chats
    # ------------------------------------------------------------------
    def open_chat_with(self, name: str):
        self.ensure_chat_window(name, focus=True)
        threading.Thread(target=self.engine.open_chat, args=(name, True), daemon=True).start()

    def ensure_chat_window(self, name: str, focus: bool = False):
        w = self.chat_windows.get(name)
        if w:
            if focus:
                self._focus_window(w)
            return w
        w = ChatWindow(name, self.engine)
        w.closed.connect(self._on_chat_window_closed)
        w.activated.connect(self._on_chat_window_activated)
        self.chat_windows[name] = w
        self._hook_window_mute(w, "dm", name)
        self._hook_window_style(w, "dm", name)
        self._hook_window_draft(w, "dm", name)
        w.unblock_requested.connect(functools.partial(self.set_blocked, name, False))
        w.update_blocked()
        self._clear_unread("dm", name)
        if focus:
            self._focus_window(w)
        return w

    def _on_link_closed(self, _name: str):
        self._schedule_buddy_refresh()

    def _on_chat_window_activated(self, w):
        self._clear_unread("dm", w.name)

    def _on_group_window_activated(self, w):
        self._clear_unread("group", w.group_id)

    def _on_nav_clicked(self, index: int):
        self.stack.setCurrentIndex(index)

    def _on_nav_toggled(self, _button, _checked: bool):
        self._refresh_nav()

    def _on_chat_window_closed(self, w):
        # the encrypted link stays up on purpose: presence, typing and delivery keep working
        if self.chat_windows.get(w.name) is w:
            del self.chat_windows[w.name]

    def on_chat_message(self, name: str, text: str):
        w = self.chat_windows.get(name)
        if w:
            w.render_messages()
            if w.is_viewed():
                threading.Thread(target=self.engine.mark_read, args=(name,), daemon=True).start()
                self._chats_sig = None
                self._schedule_chats_refresh()
                return
        self._bump_unread("dm", name)
        self._sync_unread_with_history("dm", name)
        self._notify(self.engine.display_name(name), self._unread_summary("dm", name, text), ("dm", name))

    def on_reaction_received(self, key: str, who: str, emoji: str, text: str):
        """Somebody reacted to one of MY messages: a tray notification (silent while that chat is
        open in front of you, or muted)."""
        if key.startswith("#group:"):
            gid = key[len("#group:") :]
            w, target = self.group_windows.get(gid), ("group", gid)
            info = self.engine.groups.get(gid)
            title = info["name"] if info else "Group"
            who_txt = self.engine.display_name(who)
        else:
            w, target = self.chat_windows.get(key), ("dm", key)
            title = self.engine.display_name(key)
            who_txt = ""
        if w is not None and w.is_viewed():
            return
        snippet = text if len(text) <= 40 else text[:39] + "\u2026"
        msg = (
            f"{who_txt} reacted {emoji} to: \u201c{snippet}\u201d"
            if who_txt
            else f"reacted {emoji} to: \u201c{snippet}\u201d"
        )
        self._notify(title, msg, target)

    def on_render_needed(self, name: str):
        w = self.chat_windows.get(name)
        if w:
            w.render_messages()
        self._chats_sig = None
        self._schedule_chats_refresh()

    def on_receipt_updated(self, key: str):
        if key.startswith("#group:"):
            gw = self.group_windows.get(key[len("#group:") :])
            if gw:
                gw.render_messages()
        else:
            w = self.chat_windows.get(key)
            if w:
                w.render_messages()
        self._chats_sig = None
        self._schedule_chats_refresh()

    def on_typing(self, name: str, gid: str, typing: bool):
        if gid:
            gw = self.group_windows.get(gid)
            if gw:
                gw.set_member_typing(name, typing)
            return
        if typing:
            self._typing_dm[name] = time.time() + self._ui.typing_expire_ms / 1000
            QTimer.singleShot(
                self._ui.typing_expire_ms + self._ui.typing_refresh_margin_ms, self._schedule_buddy_refresh
            )
        else:
            self._typing_dm.pop(name, None)
        w = self.chat_windows.get(name)
        if w:
            w.set_peer_typing(typing)
        self._schedule_buddy_refresh()

    def on_profile_updated(self, name: str):
        w = self.chat_windows.get(name)
        if w:
            w.refresh_title()
            w.set_avatar((self.engine.peer_profiles.get(name) or {}).get("avatar"))
        self._chats_sig = None
        self._schedule_chats_refresh()
        self._schedule_buddy_refresh()

    # ------------------------------------------------------------------
    # groups
    # ------------------------------------------------------------------
    def refresh_group_list(self):
        """Groups, most recently active first, laid out like the chat list: avatar, name, time of
        the last message, its preview (with the sender), member count and the unread badge.

        Called on every change that could matter; the list is only rebuilt when what it would show
        is different (so it stays live without flicker)."""
        me = self.engine.my_name
        groups = self.engine.groups.list_all()
        last = {gid: self.engine.history.last_entry(group_history_key(gid)) for gid in groups}
        order = sorted(groups, key=lambda g: (-(last[g]["ts"] if last[g] else 0), groups[g]["name"].casefold()))
        data = []
        for gid in order:
            info, e = groups[gid], last[gid]
            others = [m for m in info["members"] if m != me]
            state = message_state(e, others) if (e and e["sender"] == me) else None
            data.append(
                (
                    gid,
                    info["name"],
                    tuple(info["members"]),
                    e["id"] if e else None,
                    e["text"] if e else None,
                    state,
                    self._unread.get(("group", gid), 0),
                    sum(1 for m in others if self.engine.is_online(m)),
                    self.is_muted("group", gid),
                    gid in self._mentions,
                    info.get("icon_ts", 0),
                    self.draft_for("group", gid),
                )
            )
        sig = (tuple(data), theme.COLORS.get("highlight"), theme.COLORS.get("panel_bg"))
        if sig == self._groups_sig:
            self._refresh_nav()
            return
        self._groups_sig = sig
        self.group_list.clear()
        self._group_ids = []
        for gid in order:
            row = self._group_row(gid, groups[gid], last[gid])
            it = QListWidgetItem()
            it.setData(Qt.UserRole, gid)
            it.setSizeHint(row.sizeHint())
            self.group_list.addItem(it)
            self.group_list.setItemWidget(it, row)
            self._group_ids.append(gid)
        self._refresh_nav()

    def _group_row(self, gid: str, info: dict, e) -> QWidget:
        c = theme.COLORS
        me = self.engine.my_name
        unread = self._unread.get(("group", gid), 0)
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(8, 7, 8, 7)
        lay.setSpacing(10)
        lay.addWidget(make_badge(info["name"], 42, group=True, seed=group_history_key(gid), avatar=info.get("icon")))
        col = QVBoxLayout()
        col.setSpacing(2)
        top = QHBoxLayout()
        n = PlainLabel(info["name"])
        n.setStyleSheet("font-weight: bold;")
        top.addWidget(n)
        muted = self.is_muted("group", gid)
        if muted:
            top.addWidget(self._muted_icon())
        top.addStretch(1)
        if e:
            tm = QLabel(formatting.format_list_time(e["ts"]))
            tm.setStyleSheet(f"font-size: 8pt; color: {c['highlight'] if unread else c['muted_fg']};")
            top.addWidget(tm)
        col.addLayout(top)
        bot = QHBoxLayout()
        bot.setSpacing(4)
        gdraft = self.draft_for("group", gid)
        if gdraft:
            pv = self._draft_label(gdraft)
        else:
            if e:
                if e["sender"] == me:
                    rec = [m for m in info["members"] if m != me]
                    tk = QLabel()
                    tk.setPixmap(tick_pixmap(message_state(e, rec), 14))
                    bot.addWidget(tk)
                prefix = "" if e["sender"] in (me, "System") else f"{e['sender']}: "
                text = prefix + self._preview(e)
            else:
                text = "No messages yet"
            pv = PlainLabel(text)
            pv.setObjectName("Muted")
            pv.setStyleSheet("font-size: 8.5pt;")
        bot.addWidget(pv, 1)
        mention = gid in self._mentions
        if mention and unread:
            bot.addWidget(self._mention_mark())
        badge = unread_for(f"groups:{gid}", unread, muted and not mention)
        if badge:
            bot.addWidget(badge)
        col.addLayout(bot)
        online = sum(1 for m in info["members"] if m != me and self.engine.is_online(m))
        meta = QLabel(f"{len(info['members'])} members  \u00b7  {online} online")
        meta.setStyleSheet(f"font-size: 7.5pt; color: {c['muted_fg']};")
        col.addWidget(meta)
        lay.addLayout(col, 1)
        w.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        return w

    def _on_group_item(self, item):
        self.open_group_window(item.data(Qt.UserRole), focus=True)
        self.group_list.clearSelection()

    def on_create_group(self):
        names = list(self.engine.buddy_snapshot().keys())
        if not names:
            QMessageBox.information(self, "Create group", "No one discovered on the LAN yet.")
            return
        dlg = CreateGroupDialog(names, self, existing_names=[g["name"] for g in self.engine.groups.list_all().values()])
        if dlg.exec_():
            threading.Thread(
                target=self.engine.create_group, args=(dlg.group_name, dlg.selected_members), daemon=True
            ).start()
            QTimer.singleShot(self._ui.group_refresh_delay_ms, self.refresh_group_list)

    def open_group_window(self, group_id: str, focus: bool = False):
        w = self.group_windows.get(group_id)
        if w:
            if focus:
                self._focus_window(w)
            return
        info = self.engine.groups.get(group_id)
        if not info:
            return
        w = GroupWindow(group_id, info["name"], info["members"], self.engine)
        w.closed.connect(self._on_group_window_closed)
        w.left_group.connect(self.on_left_group)
        w.activated.connect(self._on_group_window_activated)
        self.group_windows[group_id] = w
        self._hook_window_mute(w, "group", group_id)
        self._hook_window_style(w, "group", group_id)
        self._hook_window_draft(w, "group", group_id)
        self._clear_unread("group", group_id)
        if focus:
            self._focus_window(w)

    def _on_group_window_closed(self, w):
        if self.group_windows.get(w.group_id) is w:
            del self.group_windows[w.group_id]

    def on_left_group(self, group_id: str):
        self.refresh_group_list()
        self._chats_sig = None
        self._schedule_chats_refresh()
        w = self.group_windows.get(group_id)
        if w:
            w.close()

    def on_group_invited(self, group_id: str, group_name: str, members: list, inviter: str):
        if self.engine.groups.get(group_id) is None:
            # I was removed from this group (or left it on another device): close it everywhere
            self.on_left_group(group_id)
            self._known_group_ids = set(self.engine.groups.list_all().keys())
            self._notify("Anvegis", f"{self.engine.display_name(inviter)} removed you from '{group_name}'")
            return
        self.refresh_group_list()
        w = self.group_windows.get(group_id)
        if w:
            w.set_members(members)
            w.render_messages()  # also picks up a new group name
        is_new = group_id not in self._known_group_ids
        self._known_group_ids = set(self.engine.groups.list_all().keys())
        if is_new:
            self._notify("Anvegis", f"{self.engine.display_name(inviter)} added you to '{group_name}'", ("group", group_id))

    def on_group_message(self, group_id: str, sender: str, text: str):
        w = self.group_windows.get(group_id)
        if w:
            w.render_messages()
            if w.is_viewed():
                threading.Thread(target=self.engine.mark_group_read, args=(group_id,), daemon=True).start()
                self._chats_sig = None
                self._schedule_chats_refresh()
                return
        mentioned = mentions_name(text, self.engine.my_name)
        self._bump_unread("group", group_id, mention=mentioned)
        info = self.engine.groups.get(group_id)
        gname = info["name"] if info else "Group"
        if mentioned:
            self._notify(f"{sender} mentioned you in {gname}", text, ("group", group_id), force=True)
        else:
            count = self._unread.get(("group", group_id), 0)
            self._notify(gname, f"{sender}: {text}" if count <= 1 else f"{count} new messages", ("group", group_id))

    def on_group_render_needed(self, group_id: str):
        self.refresh_group_list()  # keeps "N members" in the Groups tab current
        w = self.group_windows.get(group_id)
        if w:
            w.render_messages()
        self._chats_sig = None
        self._schedule_chats_refresh()

    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # quit / close
    # ------------------------------------------------------------------
    def closeEvent(self, e):
        if not self._quitting and self.tray and self.config["minimize_to_tray"]:
            e.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray.showMessage(
                    "Anvegis",
                    "Still running in the tray. Right-click the icon to quit.",
                    QSystemTrayIcon.NoIcon,
                    self._ui.tray_hint_ms,
                )
            return
        self.quit_app()
        e.accept()

    def quit_app(self):
        if self._quitting:
            return
        self._quitting = True
        for w in list(self.chat_windows.values()) + list(self.group_windows.values()):
            w.blockSignals(True)
            w.close()
        self.engine.shutdown()
        if self.tray:
            self.tray.hide()
        QApplication.quit()
