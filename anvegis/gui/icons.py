"""Icons drawn at runtime (inline SVG + QPainter): no image files, no CDN."""

from __future__ import annotations

import hashlib
import math

from PyQt5.QtCore import QByteArray, QPointF, QRectF, QSize, Qt
from PyQt5.QtGui import (
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPainterPath,
    QPixmap,
    QPolygonF,
)
from PyQt5.QtSvg import QSvgRenderer
from PyQt5.QtWidgets import QLabel, QToolButton

from anvegis.gui import theme
from anvegis.gui.theme import fonts

_SVG = {
    "people": '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-4 3-6 6.5-6s6.5 2 6.5 6"/>'
    '<path d="M16 4.6a3.5 3.5 0 0 1 0 6.8"/><path d="M18 14.3c2.3.7 3.5 2.6 3.5 5.7"/>',
    "chat": '<path d="M5 4h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H10l-5 4v-4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z"/>'
    '<path d="M8.5 10.5h.01M12 10.5h.01M15.5 10.5h.01" stroke-width="2.8"/>',
    "clock": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    "check": '<path d="M4.5 12.5l4.5 4.5L19.5 7"/>',
    "check2": '<path d="M1.8 12.8l4.4 4.4L15.2 8"/><path d="M9.8 16.8l.9.9L21.4 7"/>',
    "alert": '<circle cx="12" cy="12" r="9"/><path d="M12 7.5v5.5M12 16.5h.01" stroke-width="2.6"/>',
    "mic": '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21M9 21h6"/>',
    "play": '<path d="M7.5 4.5v15l12-7.5z"/>',
    "pause": '<path d="M8.5 5v14M15.5 5v14" stroke-width="3"/>',
    "file": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5M12 7.8h.01" stroke-width="2.4"/>',
    "shield": '<path d="M12 3l7.5 3v5.5c0 4.6-3.2 7.9-7.5 9.5-4.3-1.6-7.5-4.9-7.5-9.5V6z"/><path d="M8.6 12l2.4 2.4 4.4-4.6"/>',
    "user": '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.4 3.6-7 8-7s8 2.6 8 7"/>',
    "calendar": '<rect x="3.5" y="5" width="17" height="15" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    "lock": '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    "quote": '<path d="M9 7H6a2 2 0 0 0-2 2v3a2 2 0 0 0 2 2h2.5c0 2-1 3-3 3.5M20 7h-3a2 2 0 0 0-2 2v3a2 2 0 0 0 2 2h2.5c0 2-1 3-3 3.5"/>',
    "spark": '<path d="M12 3l2.2 6.3L20.5 11.5l-6.3 2.2L12 20l-2.2-6.3L3.5 11.5l6.3-2.2z"/>',
    "group": '<circle cx="12" cy="5.5" r="2.8"/><circle cx="5" cy="18" r="2.8"/><circle cx="19" cy="18" r="2.8"/>'
    '<path d="M10.6 8l-4.2 7.6M13.4 8l4.2 7.6M7.9 18h8.2"/>',
    "attach": '<path d="M20.5 11.5l-8.2 8.2a5 5 0 0 1-7.1-7.1l8.8-8.8a3.3 3.3 0 0 1 4.7 4.7l-8.8 8.8'
    'a1.7 1.7 0 0 1-2.4-2.4l7.9-7.9"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V18a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "trash": '<path d="M4 7h16"/><path d="M9 7V4h6v3"/><path d="M6 7l1 13h10l1-13"/><path d="M10 11v6M14 11v6"/>',
    "send": '<path d="M21 3L10.5 13.5M21 3l-7 18-3.5-7.5L3 10z"/>',
    "emoji": '<circle cx="12" cy="12" r="9"/><path d="M8 14c1 1.6 2.4 2.4 4 2.4s3-.8 4-2.4"/>'
    '<path d="M9 9.8v.4M15 9.8v.4" stroke-width="2.6"/>',
    "settings": '<path d="M4 6h9M19 6h1M4 12h3M13 12h7M4 18h11M21 18h-1"/>'
    '<circle cx="16" cy="6" r="2.2"/><circle cx="10" cy="12" r="2.2"/><circle cx="18" cy="18" r="2.2"/>',
    "search": '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "timer": '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2M9.5 3h5"/>',
    "timer_on": '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2M9.5 3h5"/><circle cx="19" cy="5" r="2.8" fill="#ec4899" stroke="none"/>',
    "star": '<path d="M12 3.5l2.6 5.4 5.9.8-4.3 4.1 1 5.9L12 16.9l-5.2 2.8 1-5.9-4.3-4.1 5.9-.8z"/>',
    "block": '<circle cx="12" cy="12" r="9"/><path d="M5.7 5.7l12.6 12.6"/>',
    "palette": '<path d="M12 3a9 9 0 1 0 0 18c1.4 0 2-1 2-2 0-.6-.3-1-.6-1.4-.3-.4-.4-.7-.4-1.1 0-.9.7-1.5 1.6-1.5H17a4 4 0 0 0 4-4c0-4.4-4-8-9-8z"/><path d="M7.5 11h.01M10 7.5h.01M14.5 7.5h.01M17 11h.01" stroke-width="2.6"/>',
    "forward": '<path d="M15 8l5 5-5 5"/><path d="M20 13H9a5 5 0 0 0-5 5v1"/>',
    "bell": '<path d="M6 16v-5a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
    "bell_off": '<path d="M6 16v-5a6 6 0 0 1 9-5.2M18 11v5l1.5 2H6"/><path d="M10 20a2 2 0 0 0 4 0"/><path d="M4 4l16 16"/>',
    "pin": '<path d="M9 4h6l-1 6 3 3H7l3-3z"/><path d="M12 13v7"/>',
    "reply": '<path d="M9 8L4 13l5 5"/><path d="M4 13h10a6 6 0 0 1 6 6v1"/>',
    "edit": '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
    "up": '<path d="M6 15l6-6 6 6"/>',
    "down": '<path d="M6 9l6 6 6-6"/>',
    "backup": '<path d="M12 4v10M8 10l4 4 4-4"/><path d="M5 15v3a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-3"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "refresh": '<path d="M20 11a8 8 0 1 0-2.3 6.3"/><path d="M20 4v7h-7"/>',
    "user_plus": '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-4 3-6 6.5-6s6.5 2 6.5 6"/><path d="M19 8v6M16 11h6"/>',
    "logout": '<path d="M9 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h4"/><path d="M16 8l4 4-4 4M20 12H9"/>',
}


def _render(name: str, color: str, size: int, dpr: float = 2.0, stroke: float = 1.9) -> QPixmap:
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="{stroke}" stroke-linecap="square" stroke-linejoin="miter">'
        f"{_SVG[name]}</svg>"
    )
    r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    r.render(p, QRectF(0, 0, size, size))
    p.end()
    return pm


def icon(name: str, color: str = None, size: int = 22) -> QIcon:
    return QIcon(_render(name, color or theme.COLORS["fg"], size))


class IconButton(QToolButton):
    """Flat icon button that recolors itself when the theme changes."""

    def __init__(self, icon_name: str, tooltip: str = "", size: int = 22, color_key: str = "fg", parent=None):
        super().__init__(parent)
        self.icon_name = icon_name
        self.icon_size = size
        self.color_key = color_key
        self.setToolTip(tooltip)
        self.setCursor(Qt.PointingHandCursor)
        self.setIconSize(QSize(size, size))
        self.setAutoRaise(True)
        theme.register(self)
        self.retheme()

    def retheme(self):
        key = self.color_key
        color = "#ffffff" if key == "white" else theme.COLORS.get(key, theme.COLORS["fg"])
        self.setIcon(icon(self.icon_name, color, self.icon_size))

    def set_icon_name(self, name: str):
        self.icon_name = name
        self.retheme()


# flat, muted colours for user badges - each name always gets the same one
BADGE_COLORS = [
    "#4f6f8f",
    "#5f7f4f",
    "#9a6338",
    "#7f5570",
    "#487f80",
    "#8c7a38",
    "#6f6252",
    "#9a4f4f",
]


def badge_gradient(name: str):
    """(colour, colour) - kept as a pair for older callers; both are the same flat colour now."""
    h = int(hashlib.md5(name.encode(), usedforsecurity=False).hexdigest()[:6], 16)
    c = BADGE_COLORS[h % len(BADGE_COLORS)]
    return (c, c)


def badge_color(name: str) -> str:
    return badge_gradient(name)[0]


def initials(name: str) -> str:
    parts = name.strip().split()
    if len(parts) >= 2:
        return (parts[0][0] + parts[1][0]).upper()
    return name[:2].upper() if len(name) >= 2 else (name[:1].upper() or "?")


# Every group gets its OWN badge colour, derived from the group's id, so a group looks the same on
# everybody's screen. (Same flat colours as people; the group's initials are shown on it.)
GROUP_GLYPHS = ("",)  # kept for older callers; groups show their initials now


def group_style(seed: str):
    """``(colour, colour, "")`` for a group, from its id."""
    h = hashlib.sha256(seed.encode("utf-8")).digest()
    c = BADGE_COLORS[h[0] % len(BADGE_COLORS)]
    return c, c, ""


def make_badge(
    name: str, size: int = 38, group: bool = False, seed: str = None, avatar: str = None, viewable: bool = False
) -> QLabel:
    """Square avatar: the photo (``avatar`` = base64 JPEG/PNG) if there is one; otherwise a flat coloured
    box with the initials of the person or group (``seed`` = the group's id picks its colour)."""
    if avatar:
        from anvegis.gui.avatars import PhotoLabel, avatar_pixmap

        pm = avatar_pixmap(avatar, size)
        if pm is not None:
            pic = PhotoLabel(avatar, name) if viewable else QLabel()
            pic.setFixedSize(size, size)
            pic.setPixmap(pm)
            pic.setStyleSheet("background: transparent;")
            return pic
    a, b = badge_gradient(name)
    if group and seed:
        a, b, _glyph = group_style(seed)
    lbl = QLabel(initials(name))
    lbl.setFixedSize(size, size)
    lbl.setAlignment(Qt.AlignCenter)
    lbl.setStyleSheet(
        f"background: {a}; color: white; border-radius: 2px; font-family: {fonts.HEADING};"
        f"font-weight: bold; font-size: {max(8, int(size * 0.30))}pt;"
    )
    return lbl


def draw_logo(p: QPainter, s: float) -> None:
    """The Anvegis logo: a faceted green crystal (hexagon) with a bright four-point star in the middle."""
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    cx = cy = s / 2.0
    radius = s * 0.47
    # six corners of a pointy-top hexagon, starting at the top and going clockwise
    corners = [
        QPointF(cx + radius * math.cos(math.radians(-90 + 60 * i)), cy + radius * math.sin(math.radians(-90 + 60 * i)))
        for i in range(6)
    ]
    # six facets, lit from the top left: lightest at the top left, darkest at the bottom right
    shades = ["#6fdcae", "#46c294", "#2f9e73", "#1f7656", "#2a8a66", "#58cfa1"]
    centre = QPointF(cx, cy)
    for i in range(6):
        p.setBrush(QColor(shades[i]))
        p.drawPolygon(QPolygonF([centre, corners[i], corners[(i + 1) % 6]]))
    # four-point star: long points up and down, shorter ones left and right
    tall, wide, waist = s * 0.27, s * 0.20, s * 0.055
    p.setBrush(QColor("#ffffff"))
    p.drawPolygon(
        QPolygonF(
            [
                QPointF(cx, cy - tall),
                QPointF(cx + waist, cy - waist),
                QPointF(cx + wide, cy),
                QPointF(cx + waist, cy + waist),
                QPointF(cx, cy + tall),
                QPointF(cx - waist, cy + waist),
                QPointF(cx - wide, cy),
                QPointF(cx - waist, cy - waist),
            ]
        )
    )


def _logo_pixmap(size: int, unread: int = 0, dpr: float = 2.0) -> QPixmap:
    """The Anvegis logo as a pixmap (with a small square counter in the corner when there are unread messages)."""
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    s = float(size)
    draw_logo(p, s)
    if unread:
        r = s * 0.46
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#c0392b"))
        p.drawRect(QRectF(s - r, 0, r, r))
        f = QFont()
        f.setBold(True)
        f.setPixelSize(int(r * 0.62))
        p.setFont(f)
        p.setPen(QColor("white"))
        p.drawText(QRectF(s - r, 0, r, r), Qt.AlignCenter, str(unread) if unread < 10 else "+")
    p.end()
    return pm


def make_app_icon(size: int = 64, unread: int = 0) -> QIcon:
    return QIcon(_logo_pixmap(size, unread))


def make_logo_pixmap(size: int = 32) -> QPixmap:
    return _logo_pixmap(size)


def make_wordmark(height: int = 26, dpr: float = 2.0) -> QPixmap:
    """'Anvegis' in the heading font, one flat colour."""
    f = QFont()
    f.setFamilies(["Trebuchet MS", "Tahoma", "DejaVu Sans"])
    f.setBold(True)
    f.setPixelSize(int(height * 0.85))
    path = QPainterPath()
    path.addText(0, 0, f, "Anvegis")
    br = path.boundingRect()
    w = int(br.width()) + 4
    pm = QPixmap(int(w * dpr), int(height * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    path.translate(2 - br.x(), (height - br.height()) / 2 - br.y())
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(theme.COLORS["accent"]))
    p.drawPath(path)
    p.end()
    return pm


# White ticks while in flight; amber once READ - clearly different from the white "delivered" ticks
# on the green bubble of my messages.
TICK_COLORS = {"pending": "#ffffff", "sent": "#ffffff", "delivered": "#ffffff", "read": "#ffd166", "failed": "#ffb4ab"}
TICK_ICONS = {"pending": "clock", "sent": "check", "delivered": "check2", "read": "check2", "failed": "alert"}
TICK_TEXT = {"pending": "Waiting to send", "sent": "Sent", "delivered": "Delivered", "read": "Read", "failed": "Failed"}


def tick_pixmap(state: str, size: int = 16) -> QPixmap:
    """WhatsApp-style status icon: clock / one tick / two ticks / two coloured ticks / red !"""
    state = state if state in TICK_ICONS else "pending"
    return _render(TICK_ICONS[state], TICK_COLORS[state], size, stroke=2.6 if state == "read" else 2.2)


def icon_pixmap(name: str, color: str, size: int = 18) -> QPixmap:
    return _render(name, color, size)
