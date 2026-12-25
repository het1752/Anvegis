"""Settings: profile, network (ports), general."""

from __future__ import annotations

from PyQt5.QtCore import QDate, QRegExp, Qt
from PyQt5.QtGui import QRegExpValidator
from PyQt5.QtWidgets import (
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QApplication,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDoubleSpinBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from anvegis.config.settings import get_settings
from anvegis.domain.status import STATUS_PRESETS
from anvegis.gui import theme
from anvegis.gui.dialogs.common import hint
from anvegis.gui.fileutils import reveal_in_file_manager
from anvegis.gui.icons import make_app_icon, make_badge
from anvegis.network.netutil import (
    BIG_RANGE_HOSTS,
    MAX_REACH_ENTRIES,
    ReachEntryError,
    get_local_ip,
    normalize_reach_entries,
    parse_reach_entry,
    reach_host_count,
)


class SettingsDialog(QDialog):
    def __init__(self, engine, config, parent=None, start_tab: int = 0):
        super().__init__(parent)
        self.engine = engine
        self.config = config
        self.setWindowTitle("Settings - Anvegis")
        self.setMinimumWidth(460)
        self.setMinimumHeight(640)
        self.setWindowIcon(make_app_icon())

        outer = QVBoxLayout(self)
        tabs = QTabWidget()
        outer.addWidget(tabs)
        tabs.addTab(self._profile_tab(), "Profile")
        tabs.addTab(self._network_tab(), "Network")
        tabs.addTab(self._general_tab(), "General")
        tabs.addTab(self._backup_tab(), "Backup")
        tabs.addTab(self._applock_tab(), "App lock")
        tabs.setCurrentIndex(start_tab)

        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("Secondary")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save")
        save.clicked.connect(self._save)
        row.addWidget(cancel)
        row.addWidget(save)
        outer.addLayout(row)
        # Enter in a text field must never press a button (it used to press Save and close the window)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

    # ---- profile ----
    def _profile_tab(self):
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setSpacing(6)
        self._avatar_b64 = self.config["avatar"]
        self.avatar_holder = QHBoxLayout()
        self.avatar_holder.setAlignment(Qt.AlignHCenter)
        lay.addLayout(self.avatar_holder)
        self._show_avatar()
        photo_row = QHBoxLayout()
        photo_row.addStretch(1)
        b_photo = QPushButton("Choose photo...")
        b_photo.setObjectName("Secondary")
        b_photo.clicked.connect(self._choose_photo)
        b_clear = QPushButton("Remove")
        b_clear.setObjectName("Secondary")
        b_clear.clicked.connect(self._remove_photo)
        photo_row.addWidget(b_photo)
        photo_row.addWidget(b_clear)
        photo_row.addStretch(1)
        lay.addLayout(photo_row)
        n = QLabel(self.engine.my_name)
        n.setObjectName("ProfileName")
        n.setAlignment(Qt.AlignCenter)
        lay.addWidget(n)
        lay.addWidget(
            hint(
                "This is your account name (what people search for). The details below "
                "are shared only with people you chat with."
            )
        )

        lay.addWidget(QLabel("Full name"))
        self.full_name = QLineEdit(self.config["full_name"])
        self.full_name.setMaxLength(get_settings().limits.name_max)
        self.full_name.setPlaceholderText("e.g. alice")
        lay.addWidget(self.full_name)

        lay.addWidget(QLabel("Date of birth"))
        row = QHBoxLayout()
        self.dob_chk = QCheckBox("Share")
        self.dob_edit = QDateEdit()
        self.dob_edit.setCalendarPopup(True)
        self.dob_edit.setDisplayFormat("dd MMM yyyy")
        self.dob_edit.setDateRange(QDate(1900, 1, 1), QDate.currentDate())
        dob = self.config["dob"]
        qd = QDate.fromString(dob, "yyyy-MM-dd") if dob else QDate()
        self.dob_chk.setChecked(qd.isValid())
        self.dob_edit.setDate(qd if qd.isValid() else QDate(2000, 1, 1))
        self.dob_edit.setEnabled(self.dob_chk.isChecked())
        self.dob_chk.toggled.connect(self.dob_edit.setEnabled)
        row.addWidget(self.dob_chk)
        row.addWidget(self.dob_edit, 1)
        lay.addLayout(row)

        top = QHBoxLayout()
        top.addWidget(QLabel("Bio / quote"))
        top.addStretch(1)
        self.bio_count = QLabel("")
        self.bio_count.setObjectName("Hint")
        top.addWidget(self.bio_count)
        lay.addLayout(top)
        self.bio = QPlainTextEdit(self.config["bio"][: get_settings().limits.bio_max])
        self.bio.setPlaceholderText("Write something about yourself... (max 500 characters)")
        self.bio.setFixedHeight(104)
        self.bio.textChanged.connect(self._bio_changed)
        lay.addWidget(self.bio)
        self._bio_changed()

        lay.addWidget(QLabel("Status"))
        self._presets = {text: (emoji, text) for emoji, text in STATUS_PRESETS}
        self.status_combo = QComboBox()
        self.status_combo.addItems(list(self._presets.keys()))
        cur = next((t for e, t in STATUS_PRESETS if e == self.engine.my_status_emoji), STATUS_PRESETS[0][1])
        self.status_combo.setCurrentText(cur)
        lay.addWidget(self.status_combo)
        lay.addWidget(hint("Others see you as Online, Away or Not available - and as Offline when Anvegis is closed."))

        lay.addWidget(QLabel("Security identity (ML-DSA-65) fingerprint"))
        self.fp_label = QLabel(self.engine.identity.fingerprint())
        self.fp_label.setObjectName("Mono")
        self.fp_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.fp_label)
        lay.addWidget(
            hint(
                "Read this out to a colleague over a phone call (not text/email) to confirm "
                "you're really talking to each other - like comparing a safety number in Signal."
            )
        )
        rot = QPushButton("Rotate identity key now")
        rot.setObjectName("Secondary")
        rot.clicked.connect(self._rotate)
        lay.addWidget(rot)
        lay.addStretch(1)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setWidget(inner)
        return sc

    def _redetect_ip(self):
        self.ip_edit.setText(get_local_ip())

    def _open_receive_dir(self):
        reveal_in_file_manager(self.dir_edit.text())

    def _bio_changed(self):
        t = self.bio.toPlainText()
        if len(t) > get_settings().limits.bio_max:
            self.bio.blockSignals(True)
            self.bio.setPlainText(t[: get_settings().limits.bio_max])
            self.bio.moveCursor(self.bio.textCursor().End)
            self.bio.blockSignals(False)
            t = t[: get_settings().limits.bio_max]
        self.bio_count.setText(f"{len(t)} / {get_settings().limits.bio_max}")

    def _rotate(self):
        r = QMessageBox.question(
            self,
            "Rotate identity key",
            "This generates a brand new identity key right now (normally every 30 days).\n\n"
            "People who already trust your current key accept the new one automatically "
            "(it's signed by your current key as proof of continuity). Proceed?",
        )
        if r != QMessageBox.Yes:
            return
        self.engine.rotate_identity_now()
        self.fp_label.setText(self.engine.identity.fingerprint())
        QMessageBox.information(self, "Rotated", "Your identity key has been rotated.")

    # ---- network ----
    def _network_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(8)

        lay.addWidget(QLabel("Your IP address"))
        row = QHBoxLayout()
        self.ip_edit = QLineEdit(get_local_ip())
        self.ip_edit.setReadOnly(True)
        row.addWidget(self.ip_edit, 1)
        ref = QPushButton("Re-detect")
        ref.setObjectName("Secondary")
        ref.clicked.connect(self._redetect_ip)
        row.addWidget(ref)
        lay.addLayout(row)
        lay.addWidget(
            hint(
                "Detected automatically - nothing to type. Anvegis re-checks it every few "
                "seconds, so it follows you if you switch Wi-Fi or plug in a cable."
            )
        )

        sep = QFrame()
        sep.setObjectName("Separator")
        lay.addWidget(sep)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignLeft)
        self.chat_spin = QSpinBox()
        self.chat_spin.setRange(1024, 65535)
        self.chat_spin.setValue(self.engine.chat_port)
        self.file_spin = QSpinBox()
        self.file_spin.setRange(1024, 65535)
        self.file_spin.setValue(self.engine.file_port)
        form.addRow("Chat port (messages):", self.chat_spin)
        form.addRow("File port (receiving files):", self.file_spin)
        lay.addLayout(form)

        reset = QPushButton(
            f"Reset to defaults ({get_settings().network.chat_port} / {get_settings().network.file_port})"
        )
        reset.setObjectName("Secondary")
        reset.clicked.connect(self._reset_ports)
        lay.addWidget(reset)
        sep2 = QFrame()
        sep2.setObjectName("Separator")
        lay.addWidget(sep2)
        # ---- networks the USER wants to reach (empty by default: nothing is searched until he adds one) ----
        self._reach = normalize_reach_entries(self.config["reach_networks"])[0]
        self.scan_chk = QCheckBox("Search the networks below for people (behind routers)")
        self.scan_chk.setChecked(bool(self.config["scan_subnets"]))
        lay.addWidget(self.scan_chk)
        lay.addWidget(QLabel("Networks I want to reach (private only):"))
        self.reach_list = QListWidget()
        self.reach_list.setMinimumHeight(96)
        self.reach_list.setMaximumHeight(150)
        self.reach_list.setToolTip("Nothing is searched until you add a network here.")
        colors = theme.COLORS
        self.reach_list.setStyleSheet(  # the general list highlight is too faint to see which entry is selected
            f"QListWidget::item {{ padding: 4px; }}"
            f"QListWidget::item:selected {{ background-color: {colors['accent']}; color: {colors['accent_text']}; }}"
        )
        lay.addWidget(self.reach_list)
        add_row = QHBoxLayout()
        self.reach_edit = QLineEdit()
        self.reach_edit.setPlaceholderText("10.20.3.0/24  or  10.20.3.4")
        self.reach_edit.setMaxLength(18)
        self.reach_edit.setValidator(QRegExpValidator(QRegExp(r"[0-9./]{0,18}"), self))  # nothing else can be typed
        self.reach_edit.returnPressed.connect(self._reach_add)
        add_row.addWidget(self.reach_edit, 1)
        add_btn = QPushButton("Add")
        add_btn.clicked.connect(self._reach_add)
        add_row.addWidget(add_btn)
        lay.addLayout(add_row)
        self.reach_msg = QLabel("")
        self.reach_msg.setWordWrap(True)
        self.reach_msg.setTextFormat(Qt.PlainText)
        lay.addWidget(self.reach_msg)
        self.reach_pref_chk = QCheckBox("Preferred (searched first and more often)")
        lay.addWidget(self.reach_pref_chk)
        btn_row = QHBoxLayout()
        star = QPushButton("Star / unstar selected")
        star.setObjectName("Secondary")
        star.clicked.connect(self._reach_toggle_pref)
        btn_row.addWidget(star)
        rem = QPushButton("Remove selected")
        rem.setObjectName("Secondary")
        rem.clicked.connect(self._reach_remove)
        btn_row.addWidget(rem)
        lay.addLayout(btn_row)
        self._reach_refresh()
        lay.addWidget(
            hint(
                "Nothing is searched until you add a network. A broadcast never crosses a router, so people on "
                "10.20.3.x and 10.20.7.x cannot find each other by it. Add the private network (or one address) "
                "you want to reach: Anvegis then sends tiny direct packets ONLY there, answers only people inside "
                "it, and shares addresses only inside it. Private ranges only (such as 10.x or 172.16-31.x), at "
                "most /16. Your routers decide the route. Allow TCP "
                f"{get_settings().network.chat_port}/{get_settings().network.file_port} and UDP "
                f"{get_settings().network.discovery_port} between the networks."
            )
        )
        lay.addWidget(
            hint(
                "Anvegis uses two TCP ports: one for chat messages and one for incoming files. Everyone on your LAN "
                "can use different ports - Anvegis announces yours automatically. Discovery uses UDP "
                f"{get_settings().network.discovery_port} (fixed). If a firewall is on, allow these ports. "
                "Changes apply immediately; open chats stay connected."
            )
        )
        lay.addStretch(1)
        scroll = QScrollArea()  # the tab can be taller than a small window: scroll instead of squeezing the text
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(w)
        return scroll

    def _reset_ports(self):
        self.chat_spin.setValue(get_settings().network.chat_port)
        self.file_spin.setValue(get_settings().network.file_port)

    # ---- general ----
    def _general_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)
        lay.addWidget(QLabel("Theme"))
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(["Graphite (dark)", "Paper (light)"])
        self.theme_combo.setCurrentIndex(1 if self.config["theme"] == "light" else 0)
        lay.addWidget(self.theme_combo)

        self.notif_chk = QCheckBox("Show desktop notifications for new messages and files")
        self.notif_chk.setChecked(bool(self.config["notifications"]))
        lay.addWidget(self.notif_chk)
        self.tray_chk = QCheckBox("Keep running in the system tray when the window is closed")
        self.tray_chk.setChecked(bool(self.config["minimize_to_tray"]))
        lay.addWidget(self.tray_chk)

        self.ask_files_chk = QCheckBox("Ask me before saving a file that someone sends me")
        self.ask_files_chk.setChecked(not bool(self.config["auto_accept_files"]))
        lay.addWidget(self.ask_files_chk)
        lay.addWidget(
            hint(
                "On: every incoming file waits for your Accept / Decline (no answer in 90 seconds = declined). "
                "Off (default): files from anyone on your network are saved automatically."
            )
        )

        lay.addWidget(QLabel("Largest file I accept from anyone (GB)"))
        self.max_file_spin = QDoubleSpinBox()
        self.max_file_spin.setDecimals(2)
        self.max_file_spin.setRange(0.01, 100000)
        self.max_file_spin.setSingleStep(1.0)
        self.max_file_spin.setSuffix(" GB")
        self.max_file_spin.setValue(float(self.config["max_file_gb"]))
        lay.addWidget(self.max_file_spin)
        lay.addWidget(
            hint(
                "Files bigger than this are refused automatically. Default 50 GB. Lower it if disk space is tight."
            )
        )

        lay.addWidget(QLabel("Received files folder"))
        row = QHBoxLayout()
        self.dir_edit = QLineEdit(self.engine.receive_dir)
        self.dir_edit.setReadOnly(True)
        row.addWidget(self.dir_edit, 1)
        br = QPushButton("Browse...")
        br.setObjectName("Secondary")
        br.clicked.connect(self._browse)
        row.addWidget(br)
        op = QPushButton("Open")
        op.setObjectName("Secondary")
        op.clicked.connect(self._open_receive_dir)
        row.addWidget(op)
        lay.addLayout(row)
        lay.addStretch(1)
        return w

    def _backup_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)
        lay.addWidget(
            hint(
                "Keep your chats safe: a backup packs your chat history, groups, contacts, identity key and "
                "preferences into ONE file, encrypted with a passphrase you choose. Use it to move Anvegis to "
                "another computer or to recover after a reinstall. (Received files are not included.)"
            )
        )
        b1 = QPushButton("Create backup...")
        b1.clicked.connect(self._create_backup)
        lay.addWidget(b1)
        lay.addSpacing(6)
        lay.addWidget(
            hint(
                "Restoring replaces the chats and keys of the account in the backup. Anvegis restarts to finish "
                "(a safety copy of the current data is kept in the Backups folder)."
            )
        )
        b2 = QPushButton("Restore from backup...")
        b2.setObjectName("Secondary")
        b2.clicked.connect(self._restore_backup)
        lay.addWidget(b2)
        lay.addStretch(1)
        return w

    # ---- app lock ----
    def _applock_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(10)
        lay.addWidget(
            hint(
                "App lock is OPTIONAL and is set per account. When it is on, your identity key and the key "
                "that decrypts your chat history are encrypted with your PIN on disk, so nobody who copies "
                "the Anvegis folder can read your chats or pose as you. The PIN itself is never stored anywhere: "
                "Anvegis only checks whether it can decrypt the keys with it."
            )
        )
        self.lock_status = QLabel("")
        self.lock_status.setWordWrap(True)
        lay.addWidget(self.lock_status)
        self.lock_on_btn = QPushButton("Turn on app lock...")
        self.lock_on_btn.clicked.connect(self._lock_enable)
        self.lock_change_btn = QPushButton("Change PIN...")
        self.lock_change_btn.setObjectName("Secondary")
        self.lock_change_btn.clicked.connect(self._lock_change)
        self.lock_off_btn = QPushButton("Turn off app lock...")
        self.lock_off_btn.setObjectName("Secondary")
        self.lock_off_btn.clicked.connect(self._lock_disable)
        self.lock_now_btn = QPushButton("Lock now  (Ctrl+L)")
        self.lock_now_btn.clicked.connect(self._lock_now)
        for b in (self.lock_on_btn, self.lock_now_btn, self.lock_change_btn, self.lock_off_btn):
            lay.addWidget(b)
        lay.addWidget(
            hint(
                "PIN rules: 8 to 15 characters with at least one lowercase letter, one UPPERCASE letter, "
                "one digit and one special character. If you forget the PIN, the encrypted history cannot be "
                "recovered - make a backup first (Backup tab). Contact names and settings files are not "
                "encrypted; chat history and keys are."
            )
        )
        lay.addStretch(1)
        self._refresh_lock_ui()
        return w

    def _refresh_lock_ui(self):
        on = self.engine.app_lock_enabled()
        self.lock_status.setText(
            "<b>App lock is ON</b> - Anvegis asks for your PIN every time it starts."
            if on
            else "<b>App lock is OFF</b> - anyone with access to this computer's Anvegis folder can read your chats."
        )
        self.lock_on_btn.setVisible(not on)
        self.lock_change_btn.setVisible(on)
        self.lock_off_btn.setVisible(on)
        self.lock_now_btn.setVisible(on)

    def _lock_enable(self):
        from anvegis.gui.dialogs.applock import SetPinDialog
        from anvegis.security.vault import VaultError

        dlg = SetPinDialog(ask_old=False, title="Turn on app lock", parent=self)
        if not dlg.exec_():
            return
        r = QMessageBox.warning(
            self,
            "Please read",
            "If you forget this PIN, your chat history and identity key CANNOT be recovered - not even by "
            "us. Make a backup (Backup tab) if you want a safety net.\n\nTurn on app lock now?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if r != QMessageBox.Yes:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.engine.enable_app_lock(dlg.new_pin)
        except (VaultError, OSError) as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "App lock", str(e))
            return
        QApplication.restoreOverrideCursor()
        self._refresh_lock_ui()
        QMessageBox.information(self, "App lock", "App lock is ON. Anvegis will ask for your PIN the next time it starts.")

    def _lock_change(self):
        from anvegis.gui.dialogs.applock import SetPinDialog
        from anvegis.security.vault import VaultError

        dlg = SetPinDialog(ask_old=True, title="Change PIN", parent=self)
        if not dlg.exec_():
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.engine.change_app_lock_pin(dlg.old_pin, dlg.new_pin)
        except VaultError as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Change PIN", str(e))
            return
        QApplication.restoreOverrideCursor()
        QMessageBox.information(self, "Change PIN", "Your PIN was changed.")

    def _lock_disable(self):
        from anvegis.gui.dialogs.applock import UnlockDialog
        from anvegis.security.vault import VaultError

        dlg = UnlockDialog(
            self.engine.vault, self.engine.my_name, mode="verify", title="Turn off app lock", parent=self
        )
        if not dlg.exec_():
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.engine.disable_app_lock(dlg.pin)
        except (VaultError, OSError) as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "App lock", str(e))
            return
        QApplication.restoreOverrideCursor()
        self._refresh_lock_ui()
        QMessageBox.information(self, "App lock", "App lock is OFF. Your keys are stored as plain files again.")

    def _lock_now(self):
        if hasattr(self.parent(), "lock_now"):
            self.accept()
            self.parent().lock_now()

    def _create_backup(self):
        from anvegis.gui.dialogs.backup_dialog import create_backup_flow

        create_backup_flow(self, self.engine)

    def _restore_backup(self):
        from anvegis.gui.dialogs.backup_dialog import restore_backup_flow

        account = restore_backup_flow(self, self.engine)
        if not account:
            return
        r = QMessageBox.question(
            self,
            "Restart Anvegis",
            f"The backup of '{account}' is ready. Anvegis has to restart to apply it.\n\nRestart now?",
        )
        if r == QMessageBox.Yes and hasattr(self.parent(), "restart_app"):
            self.parent().restart_app()
        else:
            QMessageBox.information(self, "Restore", "The backup will be applied the next time you start Anvegis.")

    def _show_avatar(self):
        while self.avatar_holder.count():
            it = self.avatar_holder.takeAt(0)
            if it.widget():
                it.widget().hide()
                it.widget().deleteLater()
        self.avatar_holder.addWidget(make_badge(self.engine.my_name, 84, avatar=self._avatar_b64, viewable=True))

    def _choose_photo(self):
        from PyQt5.QtWidgets import QFileDialog

        from anvegis.gui.avatars import AvatarError, avatar_b64_from_file

        path, _ = QFileDialog.getOpenFileName(
            self, "Choose a profile photo", "", "Pictures (*.png *.jpg *.jpeg)"
        )
        if not path:
            return
        try:
            self._avatar_b64 = avatar_b64_from_file(path, get_settings().limits.avatar_max_bytes)
        except AvatarError as e:
            QMessageBox.warning(self, "Profile photo", str(e))
            return
        self._show_avatar()

    def _remove_photo(self):
        self._avatar_b64 = ""
        self._show_avatar()

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Choose folder for received files", self.dir_edit.text())
        if d:
            self.dir_edit.setText(d)

    # ---- save ----
    # ---- networks to reach ----
    def _reach_refresh(self, msg: str = "", error: bool = False):
        self.reach_list.clear()
        total = 0
        for e in self._reach:
            net, _n = parse_reach_entry(e["net"])
            hosts = reach_host_count(net)
            total += hosts
            label = f"{'★ ' if e['pref'] else '   '}{net}    ({'1 address' if hosts == 1 else f'{hosts:,} addresses'})"
            self.reach_list.addItem(QListWidgetItem(label))
        if not msg:
            if self._reach:
                rate = max(1, get_settings().network.probe_rate_pps)
                msg = f"{len(self._reach)} network(s), {total:,} addresses - a full search takes about {max(1, round(total / rate))} s."
            else:
                msg = "The list is empty, so nothing is searched."
        self.reach_msg.setStyleSheet("color: #e06c6c;" if error else "")
        self.reach_msg.setText(msg)

    def _reach_add(self):
        try:
            net, note = parse_reach_entry(self.reach_edit.text())
        except ReachEntryError as e:
            self._reach_refresh(str(e), error=True)
            return
        if any(e["net"] == str(net) for e in self._reach):
            self._reach_refresh(f"{net} is already in the list.", error=True)
            return
        if len(self._reach) >= MAX_REACH_ENTRIES:
            self._reach_refresh(f"The list is full ({MAX_REACH_ENTRIES} entries). Remove one first.", error=True)
            return
        hosts = reach_host_count(net)
        if hosts > BIG_RANGE_HOSTS:
            rate = max(1, get_settings().network.probe_rate_pps)
            ok = QMessageBox.question(
                self,
                "Large network",
                f"{net} has {hosts:,} addresses. Anvegis will send one tiny packet to each, about {hosts // rate} s at "
                f"{rate} packets per second. Add it?",
            )
            if ok != QMessageBox.Yes:
                return
        self._reach.append({"net": str(net), "pref": self.reach_pref_chk.isChecked()})
        self.reach_edit.clear()
        if len(self._reach) == 1:
            self.scan_chk.setChecked(True)  # the user just added his first network: searching it is what he wants
        self._reach_refresh(note or "")

    def _reach_selected(self):
        row = self.reach_list.currentRow()
        return row if 0 <= row < len(self._reach) else None

    def _reach_remove(self):
        row = self._reach_selected()
        if row is not None:
            del self._reach[row]
            self._reach_refresh()

    def _reach_toggle_pref(self):
        row = self._reach_selected()
        if row is not None:
            self._reach[row]["pref"] = not self._reach[row]["pref"]
            self._reach_refresh()
            self.reach_list.setCurrentRow(row)

    def _save(self):
        chat, file_ = self.chat_spin.value(), self.file_spin.value()
        if chat == file_:
            QMessageBox.warning(self, "Ports", "The chat port and the file port must be different.")
            return
        if (chat, file_) != (self.engine.chat_port, self.engine.file_port):
            ok, msg = self.engine.set_ports(chat, file_)
            if not ok:
                QMessageBox.warning(self, "Ports", msg + "\n\nPick another port.")
                return
        self.config["chat_port"], self.config["file_port"] = chat, file_

        self.config["full_name"] = self.full_name.text().strip()
        self.config["dob"] = self.dob_edit.date().toString("yyyy-MM-dd") if self.dob_chk.isChecked() else ""
        self.config["bio"] = self.bio.toPlainText().strip()[: get_settings().limits.bio_max]
        self.config["avatar"] = self._avatar_b64
        self.engine.set_profile(
            {
                "full_name": self.config["full_name"],
                "dob": self.config["dob"],
                "bio": self.config["bio"],
                "avatar": self._avatar_b64,
            }
        )

        emoji, preset_text = self._presets[self.status_combo.currentText()]
        self.engine.set_status(emoji, preset_text)

        new_dir = self.dir_edit.text()
        if new_dir and new_dir != self.engine.receive_dir:
            try:
                self.engine.set_receive_dir(new_dir)
            except OSError as e:
                QMessageBox.warning(self, "Folder", f"Cannot use that folder: {e}")
                return
        self.config["receive_dir"] = new_dir

        self.config["scan_subnets"] = self.scan_chk.isChecked()
        self.config["reach_networks"] = normalize_reach_entries(self._reach)[0]  # validated once more before saving
        self.engine.set_probe(self.config["scan_subnets"], self.config["reach_networks"])

        self.config["max_file_gb"] = self.max_file_spin.value()
        self.engine.set_max_file_gb(self.max_file_spin.value())
        self.config["auto_accept_files"] = not self.ask_files_chk.isChecked()
        self.engine.set_auto_accept_files(self.config["auto_accept_files"])

        self.config["notifications"] = self.notif_chk.isChecked()
        self.config["minimize_to_tray"] = self.tray_chk.isChecked()
        new_theme = "light" if self.theme_combo.currentIndex() == 1 else "dark"
        if new_theme != self.config["theme"]:
            self.config["theme"] = new_theme
            theme.apply_theme(QApplication.instance(), new_theme)
        self.config.save()
        self.accept()
