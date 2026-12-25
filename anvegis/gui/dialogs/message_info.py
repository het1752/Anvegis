"""WhatsApp-style 'Message info': sent / delivered / read times, SHA-256 and chunk verification."""

from __future__ import annotations

from PyQt5.QtCore import Qt
from anvegis.gui.widgets.common import PlainLabel
from PyQt5.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from anvegis.domain.hashing import sha256_hex
from anvegis.gui import formatting, theme
from anvegis.gui.formatting import format_bytes
from anvegis.gui.icons import icon_pixmap, make_badge, tick_pixmap

HASH_DISPLAY_CHARS = 20  # how much of a SHA-256 is shown


class MessageInfoDialog(QDialog):
    """WhatsApp-style 'Message info': sent / delivered / read times, SHA-256
    verification, and (for files) per-chunk verification stats."""

    def _chunk_label(self) -> str:
        """Chunk size as configured (``ANVEGIS_FILE_CHUNK_SIZE``), e.g. ``512 KB`` - not a hardcoded number."""
        try:
            kb = int(self._engine.cfg.transfer.chunk_size) // 1024
        except (AttributeError, TypeError, ValueError):
            return "64 KB"
        return f"{kb // 1024} MB" if kb >= 1024 and kb % 1024 == 0 else f"{kb} KB"

    def __init__(self, entry: dict, mine: bool, recipients: list, parent=None, group: bool = False, engine=None):
        super().__init__(parent)
        self._engine = engine
        self.setWindowTitle("Message info")
        self.setMinimumWidth(400)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(10)
        t = QLabel("Message info")
        t.setObjectName("Title")
        outer.addWidget(t)

        is_file = entry.get("kind") == "file"
        prev = QFrame()
        prev.setObjectName("ProfileCard")
        pl = QVBoxLayout(prev)
        pl.setContentsMargins(12, 10, 12, 10)
        if is_file:
            head = PlainLabel(f"File: {entry.get('text')}")
            head.setStyleSheet("font-weight: bold;")
            pl.addWidget(head)
            pl.addWidget(self._muted(format_bytes(entry.get("size") or 0)))
        else:
            body = PlainLabel(entry.get("text", ""))
            body.setWordWrap(True)
            body.setTextInteractionFlags(Qt.TextSelectableByMouse)
            pl.addWidget(body)
        outer.addWidget(prev)

        inner = QWidget()
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(6)
        if mine and group:
            self._group_status(il, entry, recipients)
        elif mine:
            sts = entry.get("st") or {}
            for r in recipients:
                rec = sts.get(r) or {}
                if len(recipients) > 1 or True:
                    who = PlainLabel(r)
                    who.setObjectName("Section")
                    il.addWidget(who)
                il.addWidget(
                    self._row(
                        "check",
                        "Sent",
                        formatting.format_full(rec.get("s"))
                        if rec.get("s")
                        else "waiting in the outbox - will go out when " + r + " is online",
                        tick="sent" if rec.get("s") else "pending",
                    )
                )
                il.addWidget(
                    self._row(
                        "check2",
                        "Delivered",
                        formatting.format_full(rec.get("d")),
                        tick="delivered",
                        dim=not rec.get("d"),
                    )
                )
                il.addWidget(
                    self._row("check2", "Read", formatting.format_full(rec.get("r")), tick="read", dim=not rec.get("r"))
                )
                if rec.get("f"):
                    il.addWidget(self._row("alert", "Failed", rec["f"], tick="failed"))
                il.addWidget(self._integrity_row(rec.get("v"), f"verified by {r}"))
        else:
            il.addWidget(
                self._row(
                    "check2", "Received", formatting.format_full(entry.get("rts") or entry.get("ts")), tick="delivered"
                )
            )
            if entry.get("sts"):
                il.addWidget(
                    self._row("clock", "Sent (sender's clock)", formatting.format_full(entry["sts"]), tick="pending")
                )
            il.addWidget(
                self._row(
                    "check2",
                    "Read receipt",
                    "sent to " + entry.get("sender", "") if entry.get("rs") else "not sent yet",
                    tick="read",
                    dim=not entry.get("rs"),
                )
            )
            il.addWidget(self._integrity_row(entry.get("v"), "verified on arrival"))

        if is_file:
            ch, ok = entry.get("chunks"), entry.get("chunks_ok")
            if ch:
                il.addWidget(self._info_row("Chunks", f"{ok}/{ch} verified  ({self._chunk_label()} each, SHA-256 per chunk)"))
                il.addWidget(self._info_row("Chunk re-sends", str(entry.get("retries", 0))))
            if entry.get("fsha"):
                il.addWidget(self._info_row("File SHA-256", entry["fsha"][:HASH_DISPLAY_CHARS] + "\u2026"))
        else:
            il.addWidget(
                self._info_row("Message SHA-256", sha256_hex(entry.get("text", ""))[:HASH_DISPLAY_CHARS] + "\u2026")
            )
        il.addWidget(self._info_row("Encryption", "ML-KEM-768 \u00b7 AES-256-GCM \u00b7 ML-DSA-65"))
        il.addStretch(1)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.NoFrame)
        sc.setWidget(inner)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setMinimumHeight(220)
        outer.addWidget(sc, 1)
        close = QPushButton("Close")
        close.setObjectName("Secondary")
        close.clicked.connect(self.accept)
        outer.addWidget(close)
        self.resize(440, 500)

    # ------------------------------------------------------------------
    # groups: "Read by" / "Delivered to" / "Not delivered yet", like WhatsApp
    # ------------------------------------------------------------------
    def _group_status(self, il, entry: dict, recipients: list):
        sts = entry.get("st") or {}
        read, delivered, waiting = [], [], []
        for r in recipients:
            rec = sts.get(r) or {}
            if rec.get("r"):
                read.append((r, rec["r"], rec))
            elif rec.get("d"):
                delivered.append((r, rec["d"], rec))
            else:
                waiting.append((r, rec.get("s"), rec))
        read.sort(key=lambda x: -x[1])  # newest first
        delivered.sort(key=lambda x: -x[1])
        waiting.sort(key=lambda x: x[0].casefold())
        c = theme.COLORS
        if read:
            il.addWidget(self._section(f"READ BY  \u00b7  {len(read)}"))
            for name, ts, _rec in read:
                il.addWidget(self._member_row(name, formatting.format_full(ts), "check2", "#c98a00"))
        if delivered:
            il.addWidget(self._section(f"DELIVERED TO  \u00b7  {len(delivered)}  (not read yet)"))
            for name, ts, _rec in delivered:
                il.addWidget(self._member_row(name, formatting.format_full(ts), "check2", c["muted_fg"]))
        if waiting:
            il.addWidget(self._section(f"NOT RECEIVED YET  \u00b7  {len(waiting)}"))
            for name, sent, rec in waiting:
                if rec.get("f"):
                    value, icon, color = f"failed: {rec['f']}", "alert", c["danger"]
                elif sent:
                    value, icon, color = (
                        "sent " + formatting.format_full(sent) + "  \u00b7  waiting for them",
                        "check",
                        c["muted_fg"],
                    )
                else:
                    value, icon, color = "waiting - will go out when they are online", "clock", c["muted_fg"]
                il.addWidget(self._member_row(name, value, icon, color))
        got = [rec for _n, _t, rec in read + delivered]
        if got:  # one line for the SHA-256 check of everybody who received it
            if any(rec.get("v") is False for rec in got):
                il.addWidget(self._integrity_row(False, ""))
            elif all(rec.get("v") is True for rec in got):
                il.addWidget(self._integrity_row(True, f"verified by {len(got)} member{'s' if len(got) != 1 else ''}"))
            else:
                il.addWidget(self._integrity_row(None, ""))

    def _section(self, text: str) -> QLabel:
        lbl = PlainLabel(text)
        lbl.setObjectName("Section")
        lbl.setStyleSheet("margin-top: 6px;")
        return lbl

    def _member_row(self, name: str, value: str, icon_name: str, color: str) -> QWidget:
        w = QWidget()
        hl = QHBoxLayout(w)
        hl.setContentsMargins(0, 2, 0, 2)
        hl.setSpacing(10)
        avatar = shown = None
        if self._engine is not None:
            avatar = (self._engine.peer_profiles.get(name) or {}).get("avatar")
            shown = self._engine.display_name(name)
        hl.addWidget(make_badge(name, 32, avatar=avatar))
        nm = PlainLabel(shown or name)
        nm.setStyleSheet("font-weight: bold;")
        hl.addWidget(nm)
        hl.addStretch(1)
        vl = QLabel(value)
        vl.setObjectName("Muted")
        vl.setWordWrap(True)
        vl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        hl.addWidget(vl, 2)
        ic = QLabel()
        ic.setFixedWidth(20)
        ic.setPixmap(icon_pixmap(icon_name, color, 18))
        hl.addWidget(ic)
        return w

    @staticmethod
    def _muted(text):
        label = PlainLabel(text)
        label.setObjectName("Muted")
        return label

    def _row(self, icon_name, title, value, tick=None, dim=False):
        w = QWidget()
        hl = QHBoxLayout(w)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(10)
        ic = QLabel()
        ic.setFixedWidth(22)
        if tick:
            pm = tick_pixmap(tick, 18)
            if tick in ("delivered", "sent", "pending"):
                pm = icon_pixmap(icon_name, theme.COLORS["muted_fg"] if dim else theme.COLORS["accent_hover"], 18)
            elif tick == "read":
                pm = icon_pixmap(icon_name, "#c98a00" if not dim else theme.COLORS["muted_fg"], 18)
            ic.setPixmap(pm)
        hl.addWidget(ic)
        tl = QLabel(title)
        tl.setStyleSheet("font-weight: bold;")
        hl.addWidget(tl)
        hl.addStretch(1)
        vl = QLabel(value)
        vl.setObjectName("Muted")
        vl.setWordWrap(True)
        vl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        vl.setMinimumWidth(0)
        hl.addWidget(vl, 2)
        return w

    def _integrity_row(self, verified, who):
        if verified is True:
            return self._row_simple("shield", "#2e8b57", "Integrity", f"SHA-256 {who} \u2713")
        if verified is False:
            return self._row_simple("alert", theme.COLORS["danger"], "Integrity", "SHA-256 check FAILED")
        return self._row_simple("shield", theme.COLORS["muted_fg"], "Integrity", "not verified yet")

    def _row_simple(self, icon_name, color, title, value):
        w = QWidget()
        hl = QHBoxLayout(w)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(10)
        ic = QLabel()
        ic.setFixedWidth(22)
        ic.setPixmap(icon_pixmap(icon_name, color, 18))
        hl.addWidget(ic)
        tl = QLabel(title)
        tl.setStyleSheet("font-weight: bold;")
        hl.addWidget(tl)
        hl.addStretch(1)
        vl = QLabel(value)
        vl.setObjectName("Muted")
        vl.setWordWrap(True)
        vl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        hl.addWidget(vl, 2)
        return w

    def _info_row(self, title, value):
        return self._row_simple("lock", theme.COLORS["muted_fg"], title, value)
