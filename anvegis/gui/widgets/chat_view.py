"""The scrolling message area shared by 1:1 and group chats: bubbles, status ticks, message info, file cards."""

from __future__ import annotations

import html
import json
import os
import re
import time
from collections import OrderedDict

from PyQt5.QtCore import QRectF, Qt, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QColor, QDesktopServices, QGuiApplication, QImageReader, QPainter, QPainterPath, QPixmap
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from anvegis.config.settings import get_settings
from anvegis.domain.mentions import mention_pattern
from anvegis.domain.reactions import REACTIONS
from anvegis.domain.voice import validate_voice_file
from anvegis.gui import chat_style, formatting, theme
from anvegis.gui.dialogs.image_viewer import ImageViewer
from anvegis.gui.fileutils import reveal_in_file_manager
from anvegis.gui.formatting import format_bytes
from anvegis.gui.icons import TICK_TEXT, icon_pixmap, tick_pixmap
from anvegis.gui.safe_image import ALLOWED_EXTS, MAX_IMAGE_BYTES, open_image_reader
from anvegis.gui.theme import fonts
from anvegis.gui.widgets.common import ClickableFrame, PlainLabel
from anvegis.gui.widgets.voice_player import AUDIO_AVAILABLE, VoicePlayer

MIN_BUBBLE_WIDTH = 220  # px
IMAGE_EXTS = ALLOWED_EXTS  # PNG / JPEG only (see anvegis/gui/safe_image.py)
THUMB_MAX_W, THUMB_MAX_H = 260, 200  # px
THUMB_MAX_FILE_BYTES = MAX_IMAGE_BYTES  # 7 MB: do not decode anything bigger than this for a thumbnail
_thumb_cache: OrderedDict = OrderedDict()  # (path, mtime, size) -> QPixmap | None
_THUMB_CACHE_MAX = 64
_URL_RE = re.compile(r"(https?://[^\s<>\"']+)")
LONG_MESSAGE_CHARS = 500  # longer text is collapsed behind "Read more" (WhatsApp style)
_PREVIEW_SNAP_WINDOW = 40  # when cutting the preview, back up to a space within this many characters
_expanded_messages: set = set()  # keys of long messages the user expanded; survives bubble rebuilds


def collapse_long_text(text: str, limit: int = LONG_MESSAGE_CHARS) -> tuple:
    """Return ``(preview, was_cut)`` for ``text``.

    Text up to ``limit`` characters is returned unchanged. Longer text is cut at ``limit`` characters,
    preferring a whitespace boundary so that words are not split in the middle.
    """
    if len(text) <= limit:
        return text, False
    cut = text[:limit]
    snap = max(cut.rfind(" "), cut.rfind("\n"))
    if snap >= limit - _PREVIEW_SNAP_WINDOW:
        cut = cut[:snap]
    return cut.rstrip(), True


def _escape_with_mentions(segment: str, pat, style: str) -> str:
    """HTML-escape ``segment`` and highlight every @mention in it."""
    if pat is None:
        return html.escape(segment)
    out, last = [], 0
    for m in pat.finditer(segment):
        out.append(html.escape(segment[last : m.start()]))
        out.append(f'<span style="{style}">{html.escape(m.group(0))}</span>')
        last = m.end()
    out.append(html.escape(segment[last:]))
    return "".join(out)


def _linkify(text: str, link_color: str, names=None, mention_style: str = "font-weight:bold;") -> str:
    pat = mention_pattern(names or [])
    out, last = [], 0
    for m in _URL_RE.finditer(text):
        out.append(_escape_with_mentions(text[last : m.start()], pat, mention_style))
        url, trail = m.group(1), ""
        while url and url[-1] in ".,;:!?)":
            trail, url = url[-1] + trail, url[:-1]
        out.append(f'<a href="{html.escape(url)}" style="color:{link_color};">{html.escape(url)}</a>')
        out.append(html.escape(trail))
        last = m.end()
    out.append(_escape_with_mentions(text[last:], pat, mention_style))
    return "".join(out).replace("\n", "<br>")


def is_image_path(path: str | None) -> bool:
    return bool(path) and path.lower().endswith(IMAGE_EXTS)


def image_thumbnail(path: str) -> QPixmap | None:
    """A small rounded preview of an image file (cached), or None if it cannot be shown."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    if st.st_size > THUMB_MAX_FILE_BYTES:
        return None
    key = (path, st.st_mtime_ns, st.st_size)
    if key in _thumb_cache:
        _thumb_cache.move_to_end(key)
        return _thumb_cache[key]
    pm = None
    reader = open_image_reader(path)  # None unless it is a real, small enough PNG / JPEG
    if reader is None:
        _thumb_cache[key] = None
        return None
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid() and size.width() > 0 and size.height() > 0:
        k = min(THUMB_MAX_W / size.width(), THUMB_MAX_H / size.height(), 1.0)
        reader.setScaledSize(
            size.scaled(max(1, int(size.width() * k)), max(1, int(size.height() * k)), Qt.KeepAspectRatio)
        )
        img = reader.read()
        if not img.isNull():
            src = QPixmap.fromImage(img)
            pm = QPixmap(src.size())
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(0, 0, src.width(), src.height()), 2, 2)
            p.setClipPath(clip)
            p.drawPixmap(0, 0, src)
            p.end()
    _thumb_cache[key] = pm
    while len(_thumb_cache) > _THUMB_CACHE_MAX:
        _thumb_cache.popitem(last=False)
    return pm


class _ClickLabel(QLabel):
    """A label that emits ``clicked`` (and swallows the click so the bubble doesn't open 'info')."""

    clicked = pyqtSignal()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def mousePressEvent(self, e):
        e.accept()


class Bubble(QFrame):
    delete_requested = pyqtSignal(int)
    info_requested = pyqtSignal(int)
    reply_requested = pyqtSignal(int)
    edit_requested = pyqtSignal(int)
    delete_all_requested = pyqtSignal(int)
    jump_requested = pyqtSignal(str)
    reaction_requested = pyqtSignal(int, str)  # row idx, emoji ("" = take my reaction back)
    forward_requested = pyqtSignal(int)
    pin_requested = pyqtSignal(int, bool)
    star_requested = pyqtSignal(int, bool)

    def __init__(self, row: dict, show_sender: bool, accent=None):
        super().__init__()
        c = theme.COLORS
        self.row = row
        self._press = None
        mine = row["mine"]
        fg = c["bubble_me_fg"] if mine else c["bubble_other_fg"]
        if mine and accent:  # this chat has its own colour for my bubbles
            bg = accent[0]
        else:
            bg = c["accent"] if mine else c["bubble_other"]
        edge = bg if mine else c["border"]
        self.setObjectName("Bubble")
        self._base_style = f"QFrame#Bubble {{ background: {bg}; border: 1px solid {edge}; border-radius: 2px; }}"
        self._hl_style = f"QFrame#Bubble {{ background: {bg}; border: 2px solid #e0a82e; border-radius: 2px; }}"
        self.setStyleSheet(self._base_style)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click for message info")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 5)
        lay.setSpacing(3)

        if show_sender and not mine:
            who = PlainLabel(row.get("sender_label") or row["sender"])
            who.setStyleSheet(
                f"color: {c['highlight']}; font-family: {fonts.HEADING}; font-weight: bold; font-size: 9pt;"
            )
            lay.addWidget(who)

        link_color = "#ffffff" if mine else c["link"]
        if row.get("forwarded"):
            fwd = QLabel("Forwarded")
            fwd.setStyleSheet(f"color: {fg}; font-size: 8pt; font-style: italic;")
            lay.addWidget(fwd)
        if row.get("reply"):
            lay.addWidget(self._quote_block(row["reply"], fg, mine))
        if row.get("deleted"):
            self.body = QLabel("This message was deleted")
            self.body.setStyleSheet(f"color: {fg}; font-size: 9pt; font-style: italic;")
            self.body.setContextMenuPolicy(Qt.NoContextMenu)
            lay.addWidget(self.body)
        elif row.get("ftype") == "file":
            lay.addWidget(self._file_card(row, fg, mine, link_color))
        else:
            mention_style = "font-weight:bold; color:#fff3b0;" if mine else f"font-weight:bold; color:{c['highlight']};"
            self._mention_style = mention_style
            self._link_color = link_color
            self._msg_key = str(row.get("id") or f"{row.get('ts')}:{row.get('sender')}")
            self.body = QLabel(self._body_html())
            self.body.setTextFormat(Qt.RichText)
            self.body.setWordWrap(True)
            # NOT selectable on purpose: clicks must reach the bubble (-> message info)
            self.body.setTextInteractionFlags(Qt.LinksAccessibleByMouse)
            self.body.setOpenExternalLinks(False)
            self.body.setStyleSheet(f"color: {fg}; font-family: {fonts.CHAT}; font-size: {fonts.CHAT_PT}pt;")
            self.body.linkActivated.connect(self._on_link)
            self.body.setContextMenuPolicy(Qt.NoContextMenu)
            lay.addWidget(self.body)

        if row.get("rx"):
            lay.addLayout(self._reaction_chips(row, fg, mine))

        foot = QHBoxLayout()
        foot.setSpacing(5)
        if row.get("pinned"):
            pin = QLabel()
            pin.setPixmap(icon_pixmap("pin", "#ffffff" if mine else theme.COLORS["accent_hover"], 13))
            pin.setToolTip("Pinned message")
            foot.addWidget(pin)
        if row.get("starred"):
            star = QLabel()
            star.setPixmap(icon_pixmap("star", "#e0a82e", 13))
            star.setToolTip("Starred - it will not disappear")
            foot.addWidget(star)
        foot.addStretch(1)
        clock = formatting.format_clock(row["ts"])
        self.time_lbl = QLabel(("edited  \u00b7  " + clock) if row.get("edited") and not row.get("deleted") else clock)
        self.time_lbl.setStyleSheet(f"color: {fg}; font-size: 8pt;")
        foot.addWidget(self.time_lbl)
        self.tick_lbl = QLabel()
        self.tick_lbl.setFixedSize(19, 16)
        foot.addWidget(self.tick_lbl)
        lay.addLayout(foot)
        if mine:
            self.set_state(row.get("state"))
        else:
            self.tick_lbl.hide()

    def _body_html(self) -> str:
        """HTML of the message text: full text, or a preview plus a "Read more" link for long messages."""
        row = self.row
        text = row["text"]
        names = row.get("names")
        if len(text) <= LONG_MESSAGE_CHARS:
            return _linkify(text, self._link_color, names, self._mention_style)
        link_style = f"color:{self._link_color}; font-weight:bold;"
        if self._msg_key in _expanded_messages:
            toggle = f'<br><a href="less:" style="{link_style}">Read less</a>'
            return _linkify(text, self._link_color, names, self._mention_style) + toggle
        preview, _ = collapse_long_text(text)
        toggle = f'\u2026 <a href="more:" style="{link_style}">Read more</a>'
        return _linkify(preview, self._link_color, names, self._mention_style) + toggle

    def _set_expanded(self, expanded: bool):
        """Expand / collapse a long message in place (no rebuild, so the scroll position is kept)."""
        if expanded:
            _expanded_messages.add(self._msg_key)
        else:
            _expanded_messages.discard(self._msg_key)
        self.body.setText(self._body_html())
        self.body.updateGeometry()
        self.updateGeometry()

    def _reaction_chips(self, row: dict, fg: str, mine: bool) -> QHBoxLayout:
        """Small pills under the text: "emoji count"; the one I used is outlined. Click = toggle mine."""
        c = theme.COLORS
        me = row.get("me") or ""
        counts, my = {}, (row.get("rx") or {}).get(me)
        for _who, emoji in (row.get("rx") or {}).items():
            counts[emoji] = counts.get(emoji, 0) + 1
        lay = QHBoxLayout()
        lay.setSpacing(4)
        lay.setContentsMargins(0, 2, 0, 0)
        for emoji in [e for e in REACTIONS if e in counts]:
            chip = ClickableFrame()
            chip.setCursor(Qt.PointingHandCursor)
            labels = row.get("rx_labels") or {}
            who = ", ".join(("You" if w == me else labels.get(w, w)) for w, e in sorted(row["rx"].items()) if e == emoji)
            chip.setToolTip(who)
            border = "#ffffff" if (mine and emoji == my) else (c["highlight"] if emoji == my else "transparent")
            bg = "rgba(255,255,255,0.20)" if mine else c["panel_bg_alt"]
            chip.setStyleSheet(f"QFrame {{ background: {bg}; border: 1px solid {border}; border-radius: 2px; }}")
            cl = QHBoxLayout(chip)
            cl.setContentsMargins(6, 1, 7, 1)
            cl.setSpacing(3)
            lbl = QLabel(f"{emoji} {counts[emoji]}" if counts[emoji] > 1 else emoji)
            lbl.setStyleSheet(f"color: {fg}; font-size: 9pt; border: none; background: transparent;")
            cl.addWidget(lbl)
            chip.setProperty("emoji", emoji)
            chip.clicked.connect(self._on_chip_clicked)
            lay.addWidget(chip)
        lay.addStretch(1)
        return lay

    def _on_chip_clicked(self):
        chip = self.sender()
        if chip is None or self.row.get("idx") is None:
            return
        emoji = str(chip.property("emoji"))
        mine = (self.row.get("rx") or {}).get(self.row.get("me") or "")
        self.reaction_requested.emit(self.row["idx"], "" if mine == emoji else emoji)

    def _quote_block(self, ref: dict, fg: str, mine: bool) -> QWidget:
        """The quoted message shown at the top of a reply (click = jump to the original)."""
        c = theme.COLORS
        q = ClickableFrame()
        q.setCursor(Qt.PointingHandCursor)
        q.setToolTip("Go to the original message")
        bar = "rgba(255,255,255,0.85)" if mine else c["highlight"]
        bg = "rgba(0,0,0,0.20)" if mine else c["panel_bg_alt"]
        q.setStyleSheet(f"QFrame {{ background: {bg}; border-left: 3px solid {bar}; border-radius: 0px; }}")
        ql = QVBoxLayout(q)
        ql.setContentsMargins(8, 4, 8, 4)
        ql.setSpacing(0)
        who = PlainLabel(
            "You"
            if ref.get("sender") == self._my_name_hint()
            else (ref.get("sender_label") or ref.get("sender") or "message")
        )
        who.setStyleSheet(
            f"color: {'#ffffff' if mine else c['highlight']}; font-weight: bold; font-size: 8.5pt; border: none; background: transparent;"
        )
        ql.addWidget(who)
        txt = (ref.get("text") or "").replace("\n", " ") or (
            "Original message not available" if ref.get("missing") else "Message"
        )
        if len(txt) > 90:
            txt = txt[:89] + "\u2026"
        body = PlainLabel(txt)
        body.setStyleSheet(f"color: {fg}; font-size: 8.5pt; border: none; background: transparent;")
        body.setWordWrap(True)
        ql.addWidget(body)
        q.setProperty("mid", ref.get("id", ""))
        q.clicked.connect(self._on_quote_clicked)
        return q

    def _on_quote_clicked(self):
        mid = self.sender().property("mid") if self.sender() is not None else ""
        if mid:
            self.jump_requested.emit(str(mid))

    def _my_name_hint(self) -> str:
        return self.row.get("me") or ""

    def _file_card(self, row, fg, mine, link_color):
        card = QWidget()
        card.setStyleSheet("background: transparent;")
        hl = QHBoxLayout(card)
        hl.setContentsMargins(0, 2, 0, 2)
        hl.setSpacing(10)
        box = QLabel()
        box.setFixedSize(40, 40)
        box.setAlignment(Qt.AlignCenter)
        box.setStyleSheet("background: rgba(255,255,255,0.18); border-radius: 2px;")
        voice_secs = validate_voice_file(row.get("filepath")) if AUDIO_AVAILABLE else None
        box.setPixmap(
            icon_pixmap(
                "mic" if voice_secs is not None else "file", "#ffffff" if mine else theme.COLORS["accent_hover"], 22
            )
        )
        hl.addWidget(box)
        col = QVBoxLayout()
        col.setSpacing(1)
        name = PlainLabel("Voice message" if voice_secs is not None else row["text"])
        name.setStyleSheet(f"color: {fg}; font-weight: bold; font-size: 10pt;")
        name.setMaximumWidth(230)
        name.setWordWrap(True)
        col.addWidget(name)
        if voice_secs is not None:  # only a file that passed the strict WAV check gets the inline player
            col.addWidget(VoicePlayer(row["filepath"], voice_secs, fg))
        thumb = image_thumbnail(row["filepath"]) if is_image_path(row.get("filepath")) else None
        if thumb is not None:
            pic = _ClickLabel()
            pic.setPixmap(thumb)
            pic.setCursor(Qt.PointingHandCursor)
            pic.setToolTip("Click to view the full picture")
            pic.setStyleSheet("background: transparent;")
            pic.clicked.connect(self._open_image)
            col.addWidget(pic)
        meta = format_bytes(row.get("size") or 0)
        e = row.get("entry") or {}
        if e.get("chunks"):
            meta += f"  \u00b7  {e.get('chunks_ok', 0)}/{e['chunks']} chunks verified"
        sub = QLabel(meta)
        sub.setStyleSheet(f"color: {fg}; font-size: 8pt;")
        self.meta_lbl = sub
        col.addWidget(sub)
        if row.get("filepath"):
            link = QLabel(f'<a href="open:" style="color:{link_color};">Show in folder</a>')
            link.setTextFormat(Qt.RichText)
            link.setTextInteractionFlags(Qt.LinksAccessibleByMouse)
            link.setStyleSheet("font-size: 8.5pt;")
            link.linkActivated.connect(self._on_link)
            col.addWidget(link)
        hl.addLayout(col, 1)
        return card

    def _open_image(self):
        path = self.row.get("filepath")
        if path and os.path.exists(path):
            ImageViewer(path, self.window()).exec_()

    def set_highlight(self, on: bool):
        """Outline the bubble (used for search hits and 'jump to message')."""
        self.setStyleSheet(self._hl_style if on else self._base_style)

    def clear_highlight(self):
        try:
            self.set_highlight(False)
        except RuntimeError:  # bubble already destroyed
            pass

    def refresh_meta(self):
        """File cards learn their chunk-verification stats after the transfer ends."""
        lbl = getattr(self, "meta_lbl", None)
        e = self.row.get("entry") or {}
        if lbl is not None and e.get("chunks"):
            lbl.setText(
                format_bytes(self.row.get("size") or 0)
                + f"  \u00b7  {e.get('chunks_ok', 0)}/{e['chunks']} chunks verified"
            )

    def set_state(self, state):
        state = state or "pending"
        self.tick_lbl.setPixmap(tick_pixmap(state, 16))
        self.tick_lbl.setToolTip(TICK_TEXT.get(state, ""))
        self.row["state"] = state

    def _on_link(self, href: str):
        if href == "open:":
            reveal_in_file_manager(self.row.get("filepath"))
        elif href in ("more:", "less:"):
            self._set_expanded(href == "more:")
        elif href.lower().startswith(("http://", "https://")):
            QDesktopServices.openUrl(QUrl(href))

    # click (without dragging) = message info
    def mousePressEvent(self, e):
        self._press = e.pos() if e.button() == Qt.LeftButton else None
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if (
            self._press is not None
            and e.button() == Qt.LeftButton
            and (e.pos() - self._press).manhattanLength() < 6
            and self.row.get("idx") is not None
        ):
            self.info_requested.emit(self.row["idx"])
        self._press = None
        super().mouseReleaseEvent(e)

    def contextMenuEvent(self, e):
        menu = QMenu(self)
        handlers = self._fill_menu(menu)
        handler = handlers.get(menu.exec_(e.globalPos()))
        if handler is not None:
            handler()

    def _fill_menu(self, menu: QMenu) -> dict:
        """Add the entries that apply to this message; returns ``{action: what to do when chosen}``."""
        r = self.row
        idx = r.get("idx")
        has_idx = idx is not None
        live = has_idx and not r.get("deleted")  # a real, not-deleted message
        handlers: dict = {}

        def add(label: str, fn, show: bool = True, into: QMenu = menu):
            if show:
                handlers[into.addAction(label)] = fn

        add("Reply", lambda: self.reply_requested.emit(idx), live)
        if live:
            my_reaction = (r.get("rx") or {}).get(r.get("me") or "")
            react_menu = menu.addMenu("React")
            for emoji in REACTIONS:
                send = "" if my_reaction == emoji else emoji
                add(emoji, lambda em=send: self.reaction_requested.emit(idx, em), into=react_menu)
        add("Forward...", lambda: self.forward_requested.emit(idx), live)
        starred = bool(r.get("starred"))
        add("Unstar message" if starred else "Star message", lambda: self.star_requested.emit(idx, not starred), live)
        pinned = bool(r.get("pinned"))
        add(
            "Unpin message" if pinned else "Pin message",
            lambda: self.pin_requested.emit(idx, not pinned),
            has_idx and bool(r.get("can_pin")),
        )
        add("Message info", lambda: self.info_requested.emit(idx), has_idx)
        add("Copy", lambda: QGuiApplication.clipboard().setText(r["text"]), not r.get("deleted"))
        add("Open file location", lambda: reveal_in_file_manager(r["filepath"]), bool(r.get("filepath")))
        add("Edit message", lambda: self.edit_requested.emit(idx), has_idx and bool(r.get("can_edit")))
        menu.addSeparator()
        add("Delete for me", lambda: self.delete_requested.emit(idx), has_idx)
        add(
            "Delete for everyone",
            lambda: self.delete_all_requested.emit(idx),
            live and bool(r.get("mine")),
        )
        return handlers


class ChatView(QScrollArea):
    delete_requested = pyqtSignal(int)
    info_requested = pyqtSignal(int)
    reply_requested = pyqtSignal(int)
    edit_requested = pyqtSignal(int)
    delete_all_requested = pyqtSignal(int)
    reaction_requested = pyqtSignal(int, str)
    forward_requested = pyqtSignal(int)
    pin_requested = pyqtSignal(int, bool)
    star_requested = pyqtSignal(int, bool)

    def __init__(self, show_sender: bool = False, parent=None):
        super().__init__(parent)
        self.show_sender = show_sender
        self._style = {}  # this chat's wallpaper / bubble colour (chat_style)
        self._accent = None
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._inner = QWidget()
        self._inner.setObjectName("ChatInner")
        # everything inside the message list is see-through, so the wallpaper (paintEvent) shows
        # (the theme gives every QWidget an opaque background; a widget's own stylesheet still wins)
        self._inner.setStyleSheet(
            "QWidget#ChatInner, QWidget#ChatRow { background: transparent; }"
            "QWidget#ChatInner QLabel { background: transparent; }"
        )
        self._lay = QVBoxLayout(self._inner)
        self._lay.setContentsMargins(10, 10, 10, 10)
        self._lay.setSpacing(5)
        self._lay.addStretch(1)
        self.setWidget(self._inner)

        self._rows = []
        self._keys = []
        self._start = 0
        ui = get_settings().ui
        self._page_size = ui.history_page_size
        self._bubble_ratio = ui.bubble_max_width_ratio
        self._limit = self._page_size
        self._extras = []
        self._bubbles = []  # (abs_idx, Bubble) for MY bubbles
        self._by_id = {}  # message id -> (holder widget, Bubble) for what is currently shown
        self._flash = None  # bubble currently outlined
        self._last_day = None
        self._stick_until = 0.0
        self.verticalScrollBar().rangeChanged.connect(self._on_range_changed)
        theme.register(self)

    # ---------------- public ----------------
    def set_rows(self, rows: list):
        bar = self.verticalScrollBar()
        at_bottom = bar.maximum() - bar.value() < 60
        self._rows = rows
        # Cheap keys are made only for the rows that are on screen (one page), not for the whole history.
        keys = [self._row_key(r) for r in rows[self._start :]]
        n_old = len(self._keys)
        can_append = n_old > 0 and len(keys) >= n_old and keys[:n_old] == self._keys
        if not can_append:
            self._rebuild()
            self._stick_to_bottom()
            return
        grew = len(keys) > n_old
        for i in range(self._start + n_old, len(rows)):
            self._append_row(rows[i], i)
        self._keys = keys
        self._refresh_states()
        if grew and at_bottom:
            self._stick_to_bottom()

    @staticmethod
    def _row_key(r: dict) -> tuple:
        """What decides whether a bubble must be rebuilt; two equal keys mean the bubble looks the same."""
        return (
            r["ts"],
            r["sender"],
            r.get("sender_label"),
            json.dumps(r.get("rx_labels") or {}, sort_keys=True),
            (r.get("reply") or {}).get("sender_label"),
            r["text"],
            r.get("filepath"),
            r.get("ftype"),
            r.get("edited"),
            r.get("deleted"),
            json.dumps(r.get("rx") or {}, sort_keys=True),
            r.get("pinned"),
            r.get("starred"),
            r.get("forwarded"),
            r.get("can_pin"),
            tuple(r.get("names") or ()),
        )

    def _stick_to_bottom(self):
        self._stick_until = time.monotonic() + 0.4
        self.scroll_to_bottom()
        QTimer.singleShot(0, self.scroll_to_bottom)

    def _on_range_changed(self, _lo, hi):
        if time.monotonic() < self._stick_until:
            self.verticalScrollBar().setValue(hi)

    def scroll_to_bottom(self):
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())

    def retheme(self):
        self._keys = []
        self.set_rows(self._rows)
        self.viewport().update()

    def paintEvent(self, _e):
        """The wallpaper, drawn on the viewport behind the (transparent) messages. (A scroll area's
        viewport is painted by the scroll area itself, not by the viewport widget.)"""
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        chat_style.paint_background(p, QRectF(self.viewport().rect()), self._style, QColor(theme.COLORS["bg"]))

    def set_style(self, style: dict):
        """Apply this chat's wallpaper and bubble colour (an empty dict = the normal look)."""
        style = dict(style or {})
        if style == self._style:
            return
        self._style = style
        self._accent = chat_style.accent_colors(style)
        self._keys = []  # bubbles must be rebuilt with the new colour
        self.set_rows(self._rows)
        self.viewport().update()

    # ---------------- search / jump ----------------
    def find_ids(self, query: str) -> list:
        """Ids of the messages (oldest first) whose text contains ``query`` (case-insensitive)."""
        q = (query or "").casefold().strip()
        if not q:
            return []
        return [
            r["id"]
            for r in self._rows
            if r.get("kind") == "msg" and r.get("id") and not r.get("deleted") and q in (r.get("text") or "").casefold()
        ]

    def scroll_to_id(self, mid: str, flash: bool = True) -> bool:
        """Scroll to a message (loading older ones if needed) and briefly outline it."""
        if mid not in self._by_id:
            pos = next((i for i, r in enumerate(self._rows) if r.get("id") == mid), None)
            if pos is None:
                return False
            if pos < self._start:  # it is in the part that is not shown yet
                self._limit = len(self._rows) - pos + 5
                self._keys = []
                self.set_rows(self._rows)
        hit = self._by_id.get(mid)
        if not hit:
            return False
        holder, bubble = hit
        self._stick_until = 0.0
        self.ensureWidgetVisible(holder, 0, 80)
        if flash:
            if self._flash is not None:
                self._flash.clear_highlight()
            bubble.set_highlight(True)
            self._flash = bubble
            QTimer.singleShot(1800, bubble.clear_highlight)
        return True

    def highlight_only(self, mid: str | None):
        """Outline one message permanently (the current search hit); None clears it."""
        if self._flash is not None:
            self._flash.clear_highlight()
            self._flash = None
        hit = self._by_id.get(mid) if mid else None
        if hit:
            hit[1].set_highlight(True)
            self._flash = hit[1]

    # ---------------- internals ----------------
    def _clear(self):
        for w in self._extras:
            self._lay.removeWidget(w)
            w.hide()  # gone from the screen at once (deleteLater runs a moment later)
            w.deleteLater()
        self._extras, self._bubbles, self._last_day = [], [], None
        self._by_id, self._flash = {}, None

    def _rebuild(self):
        self._clear()
        n = len(self._rows)
        self._start = max(0, n - self._limit)
        if self._start > 0:
            btn = QPushButton(f"Load earlier messages ({self._start} more)")
            btn.setObjectName("Secondary")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(self._load_earlier)
            self._insert(btn)
        if n == 0:
            hint = QLabel("No messages yet.\nWrite the first one below.")
            hint.setObjectName("Empty")
            hint.setAlignment(Qt.AlignCenter)
            self._lay.insertWidget(0, hint)
            self._extras.append(hint)
        for i in range(self._start, n):
            self._append_row(self._rows[i], i)
        self._keys = [self._row_key(r) for r in self._rows[self._start :]]
        self._refresh_states()

    def _load_earlier(self):
        self._limit += self._page_size
        self._keys = []
        self.set_rows(self._rows)

    def _insert(self, widget):
        self._lay.insertWidget(self._lay.count() - 1, widget)
        self._extras.append(widget)

    def _append_row(self, r: dict, abs_idx: int):
        day = formatting.format_day(r["ts"])
        if day != self._last_day:
            chip = QLabel(day)
            chip.setAlignment(Qt.AlignCenter)
            chip.setStyleSheet(
                f"color: {theme.COLORS['muted_fg']}; background-color: {theme.COLORS['panel_bg']};"
                f"border: 1px solid {theme.COLORS['border']}; border-radius: 2px; padding: 1px 10px; font-size: 8pt;"
            )
            holder = QWidget()
            holder.setObjectName("ChatRow")
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(0, 6, 0, 2)
            hl.addStretch(1)
            hl.addWidget(chip)
            hl.addStretch(1)
            self._insert(holder)
            self._last_day = day

        holder = QWidget()
        holder.setObjectName("ChatRow")
        hl = QHBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        if r["kind"] == "sys":
            lbl = PlainLabel(f"{r['text']}  \u00b7  {formatting.format_clock(r['ts'])}")
            lbl.setWordWrap(True)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet(f"color: {theme.COLORS['muted_fg']}; font-size: 8.5pt; font-style: italic;")
            hl.addStretch(1)
            hl.addWidget(lbl, 6)
            hl.addStretch(1)
        else:
            b = Bubble(r, self.show_sender, self._accent)
            b.delete_requested.connect(self.delete_requested)
            b.info_requested.connect(self.info_requested)
            b.reply_requested.connect(self.reply_requested)
            b.edit_requested.connect(self.edit_requested)
            b.delete_all_requested.connect(self.delete_all_requested)
            b.reaction_requested.connect(self.reaction_requested)
            b.forward_requested.connect(self.forward_requested)
            b.pin_requested.connect(self.pin_requested)
            b.star_requested.connect(self.star_requested)
            b.jump_requested.connect(self.scroll_to_id)
            if r.get("id"):
                self._by_id[r["id"]] = (holder, b)
            b.setMaximumWidth(self._max_bubble_width())
            if r["mine"]:
                hl.addStretch(1)
                hl.addWidget(b)
                self._bubbles.append((abs_idx, b))
            else:
                hl.addWidget(b)
                hl.addStretch(1)
        self._insert(holder)

    def _refresh_states(self):
        # always read the CURRENT rows - old row dicts have stale state
        for abs_idx, b in self._bubbles:
            if abs_idx < len(self._rows):
                row = self._rows[abs_idx]
                st = row.get("state")
                if st != b.row.get("state"):
                    b.set_state(st)
                b.row["entry"] = row.get("entry")  # rows hold copies of the entries: pick up the fresh one
                b.refresh_meta()

    def _max_bubble_width(self) -> int:
        return max(MIN_BUBBLE_WIDTH, int(self.viewport().width() * self._bubble_ratio))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = self._max_bubble_width()
        for holder in self._extras:
            for b in holder.findChildren(Bubble):
                b.setMaximumWidth(w)
