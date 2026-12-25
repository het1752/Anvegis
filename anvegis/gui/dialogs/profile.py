"""A contact's profile card: full name, bio, birthday, address, fingerprint."""

from __future__ import annotations

import datetime

from PyQt5.QtCore import Qt, QTimer
from anvegis.gui.widgets.common import PlainLabel
from PyQt5.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from anvegis.domain.status import status_label
from anvegis.gui import formatting, theme
from anvegis.gui.dialogs.common import fingerprint_from_pub_hex
from anvegis.gui.icons import icon_pixmap, make_badge


def _age_text(dob_iso: str) -> str:
    try:
        d = datetime.date.fromisoformat(dob_iso)
    except ValueError:
        return ""
    today = datetime.date.today()
    age = today.year - d.year - ((today.month, today.day) < (d.month, d.day))
    when = d.strftime("%d %b %Y")
    if (d.month, d.day) == (today.month, today.day):
        return f"{when}  \u00b7  {age} years  (birthday today)"
    return f"{when}  \u00b7  {age} years"


class ProfileDialog(QDialog):
    """Someone's profile card: full name, bio, birthday, address, fingerprint."""

    def __init__(self, name, info, profile, parent=None, engine=None):
        super().__init__(parent)
        info, profile = info or {}, profile or {}
        self._name, self._engine, self._info = name, engine, info
        acct = engine.account_of(name) if engine is not None else name  # the name behind the contact handle
        online = info.get("online", False)
        self.setWindowTitle(f"{acct} - Profile")
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.addWidget(make_badge(acct, 84, avatar=profile.get("avatar"), viewable=True), 0, Qt.AlignHCenter)
        lay.addSpacing(4)
        full = profile.get("full_name") or acct
        n = PlainLabel(full)
        n.setObjectName("ProfileName")
        n.setAlignment(Qt.AlignCenter)
        lay.addWidget(n)
        tag = engine.peer_tag(name) if engine is not None else ""
        if full != acct or tag:  # always show the real account name (and key tag) under a self-chosen full name
            h = PlainLabel("@" + acct + (f"   #{tag}" if tag else ""))
            h.setObjectName("Muted")
            h.setAlignment(Qt.AlignCenter)
            lay.addWidget(h)
        s = QLabel(
            ("\u25cf " + status_label(info.get("status_emoji"), info.get("status_text")))
            if online
            else "\u25cb " + formatting.format_last_seen(info.get("last_seen"))
        )
        s.setObjectName("Muted")
        s.setAlignment(Qt.AlignCenter)
        lay.addWidget(s)

        bio = profile.get("bio")
        card = QFrame()
        card.setObjectName("ProfileCard")
        cl = QHBoxLayout(card)
        cl.setContentsMargins(12, 10, 12, 10)
        q = QLabel()
        q.setPixmap(icon_pixmap("quote", theme.COLORS["accent_hover"], 20))
        q.setAlignment(Qt.AlignTop)
        cl.addWidget(q)
        bl = PlainLabel(bio if bio else "No bio yet.")
        bl.setWordWrap(True)
        bl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if not bio:
            bl.setObjectName("Muted")
        cl.addWidget(bl, 1)
        lay.addWidget(card)

        if profile.get("dob"):
            row = QHBoxLayout()
            ic = QLabel()
            ic.setPixmap(icon_pixmap("calendar", theme.COLORS["muted_fg"], 18))
            row.addWidget(ic)
            row.addWidget(QLabel(_age_text(profile["dob"]) or profile["dob"]), 1)
            lay.addLayout(row)

        sep = QFrame()
        sep.setObjectName("Separator")
        lay.addWidget(sep)
        for text in (
            f"IP address: {info.get('ip') or '(not seen yet this session)'}",
            f"Chat port: {info.get('port') or '-'}    File port: {info.get('file_port') or '-'}",
        ):
            label = QLabel(text)
            label.setObjectName("Muted")
            label.setAlignment(Qt.AlignCenter)
            lay.addWidget(label)
        self._fp = QLabel()
        self._fp.setObjectName("Mono")
        self._fp.setAlignment(Qt.AlignCenter)
        self._fp.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self._fp)
        self._trust_box = QVBoxLayout()
        self._trust_box.setSpacing(6)
        lay.addLayout(self._trust_box)
        self._lay = lay
        self._fill_trust()
        if self._engine is not None:  # the card follows the contact: a rotated key shows up without reopening
            self._seen_trust = self._trust_snapshot()
            self._follow = QTimer(self)
            self._follow.timeout.connect(self._follow_trust)
            self._follow.start(1000)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        lay.addWidget(close)
        self.setFixedWidth(400)
        self._fit()

    def _trust_snapshot(self):
        t = self._engine.trust_info(self._name)
        return (t["fingerprint"], t["status"], t["pending_fingerprint"])

    def _follow_trust(self):
        snap = self._trust_snapshot()
        if snap != self._seen_trust:
            self._seen_trust = snap
            self._fill_trust()
            self._fit()
            QTimer.singleShot(0, self._fit)  # again once the new labels have their style and word wrap
            QTimer.singleShot(60, self._fit)

    def _fit(self):
        # size to content (word-wrapped bio needs height-for-width, so compute it explicitly)
        self._lay.invalidate()  # widgets were just added / removed: forget the old size
        self._lay.activate()
        h = max(self._lay.totalHeightForWidth(400), self._lay.minimumSize().height())
        self.setMinimumHeight(h)
        self.resize(400, h)

    def _fill_trust(self):
        """Fingerprint + verification state + the actions that go with it."""
        while self._trust_box.count():
            w = self._trust_box.takeAt(0).widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        eng, name = self._engine, self._name
        if eng is None:  # opened without an engine: show the broadcast key only
            self._fp.setText(f"Security fingerprint\n{fingerprint_from_pub_hex(self._info.get('identity_pub'))}")
            return
        t = eng.trust_info(name)
        self._fp.setText(f"Security fingerprint (ML-DSA-65 identity)\n{t['fingerprint']}")

        def note(text, warn=False):
            lbl = QLabel(text)
            lbl.setObjectName("Hint")
            lbl.setWordWrap(True)
            lbl.setAlignment(Qt.AlignCenter)
            if warn:
                lbl.setStyleSheet("color: #c0392b; font-weight: bold;")
            self._trust_box.addWidget(lbl)

        def button(text, handler):
            b = QPushButton(text)
            b.clicked.connect(handler)
            self._trust_box.addWidget(b)

        status = t["status"]
        if status == "verified":
            note(f"\u2714 Verified - you compared this fingerprint with {name}.")
            button("Remove verified mark", lambda: self._set_verified(False))
        elif status == "unverified":
            note(
                f"Not verified yet. Ask {name} (in person or by phone) to read the fingerprint in THEIR "
                "Settings, and check that it matches the one above."
            )
            button("Mark as verified", lambda: self._set_verified(True))
        elif status == "changed":
            note(
                f"\u26a0 KEY CHANGED. {name} is presenting a different key (new fingerprint: "
                f"{t['pending_fingerprint']}). Connections are refused until you decide.",
                warn=True,
            )
            button("Trust the new key (I verified it)", self._trust_new)
            button("Keep the old key", self._keep_old)
        else:
            note(f"No secure connection with {name} yet - the fingerprint is pinned on the first handshake.")

    def _set_verified(self, flag: bool):
        self._engine.set_peer_verified(self._name, flag)
        self._fill_trust()
        self._fit()

    def _trust_new(self):
        ok = QMessageBox.question(
            self,
            "Trust the new key?",
            f"Only continue if {self._name} read you this NEW fingerprint themselves:\n\n"
            f"{self._engine.trust_info(self._name)['pending_fingerprint']}\n\n"
            "Otherwise you may be trusting an impostor.",
        )
        if ok == QMessageBox.Yes:
            self._engine.accept_new_peer_key(self._name)
            self._fill_trust()
            self._fit()

    def _keep_old(self):
        self._engine.keep_old_peer_key(self._name)
        self._fill_trust()
        self._fit()
