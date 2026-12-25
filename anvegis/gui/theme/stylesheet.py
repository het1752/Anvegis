"""Qt Style Sheet (QSS) generation from a colour palette: flat, square-cornered, one accent colour."""

from __future__ import annotations

from anvegis.gui.theme import fonts


def build_qss(c: dict) -> str:
    """The application style sheet for colour palette ``c``."""
    return f"""
* {{ outline: none; }}
QWidget {{ background-color: {c["bg"]}; color: {c["fg"]}; font-size: {fonts.BASE_PT}pt; font-family: {fonts.UI}; }}
QDialog, QMainWindow {{ background-color: {c["bg"]}; }}
QLabel {{ background: transparent; }}
QLabel#Section {{ color: {c["muted_fg"]}; font-family: {fonts.HEADING}; font-weight: bold; font-size: 8pt; }}
QLabel#Hint {{ color: {c["muted_fg"]}; font-size: 8pt; }}
QLabel#ProfileName {{ color: {c["fg"]}; font-family: {fonts.HEADING}; font-size: 13pt; font-weight: bold; }}
QLabel#Title {{ font-family: {fonts.HEADING}; font-size: 11pt; font-weight: bold; }}
QLabel#Muted {{ color: {c["muted_fg"]}; font-size: 8pt; }}
QLabel#Count {{ color: {c["highlight"]}; font-size: 8pt; font-weight: bold; }}
QLabel#Mono {{ font-family: {fonts.MONO}; color: {c["highlight"]}; }}
QLabel#Empty {{ color: {c["muted_fg"]}; font-size: 9pt; }}

QFrame#Panel, QWidget#Panel {{ background-color: {c["panel_bg"]}; }}
QFrame#HeaderBar {{ background-color: {c["panel_bg"]}; border-bottom: 1px solid {c["border"]}; }}
QFrame#GradLine {{ background: {c["accent"]}; border: none; min-height: 2px; max-height: 2px; }}
QFrame#NavBar {{ background-color: {c["panel_bg"]}; border: 1px solid {c["border"]}; border-radius: 0px; }}
QFrame#SearchBox {{ background-color: {c["panel_bg"]}; border: 1px solid {c["border"]}; border-radius: 2px; }}
QFrame#ProfileCard {{ background-color: {c["panel_bg_alt"]}; border: 1px solid {c["border"]}; border-radius: 2px; }}
QFrame#StatusBar {{ background-color: {c["statusbar_bg"]}; border-top: 1px solid {c["border"]}; }}
QFrame#StatusBar QLabel {{ background: transparent; color: {c["muted_fg"]}; font-size: 8pt; }}
QFrame#Separator {{ background-color: {c["border"]}; max-height: 1px; min-height: 1px; border: none; }}

QLineEdit, QSpinBox, QComboBox, QPlainTextEdit {{
    background-color: {c["panel_bg"]}; color: {c["fg"]};
    border: 1px solid {c["border"]}; border-radius: 2px; padding: 4px 6px;
    selection-background-color: {c["accent"]}; selection-color: {c["accent_text"]};
}}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{ border: 1px solid {c["accent"]}; }}
QLineEdit:disabled, QSpinBox:disabled {{ color: {c["muted_fg"]}; background-color: {c["panel_bg_alt"]}; }}
QLineEdit#Flat {{ border: none; background: transparent; padding: 2px; }}
QLineEdit[readOnly="true"] {{ color: {c["muted_fg"]}; }}
QPlainTextEdit#MsgInput {{ border-radius: 2px; padding: 6px 8px; background-color: {c["panel_bg"]}; font-family: {fonts.CHAT}; font-size: {fonts.CHAT_PT}pt; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{
    background-color: {c["panel_bg"]}; color: {c["fg"]}; border: 1px solid {c["border"]};
    selection-background-color: {c["accent"]}; selection-color: {c["accent_text"]};
}}
QSpinBox::up-button, QSpinBox::down-button {{ width: 16px; border: none; background: transparent; }}

QPushButton {{
    background-color: {c["accent"]}; color: {c["accent_text"]};
    border: 1px solid {c["accent_pressed"]}; border-radius: 2px; padding: 5px 14px;
}}
QPushButton:hover {{ background-color: {c["accent_hover"]}; }}
QPushButton:pressed {{ background-color: {c["accent_pressed"]}; }}
QPushButton:disabled {{ background-color: {c["panel_bg_alt"]}; color: {c["muted_fg"]}; border: 1px solid {c["border"]}; }}
QPushButton#Secondary {{ background-color: {c["panel_bg_alt"]}; color: {c["fg"]}; border: 1px solid {c["border"]}; }}
QPushButton#Secondary:hover {{ background-color: {c["row_hover"]}; border: 1px solid {c["accent"]}; }}
QPushButton#Danger {{ background-color: {c["danger"]}; border: 1px solid {c["danger"]}; }}

QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 2px; padding: 4px; color: {c["fg"]}; }}
QToolButton:hover {{ background-color: {c["row_hover"]}; border: 1px solid {c["border"]}; }}
QToolButton:pressed {{ background-color: {c["border"]}; }}
QToolButton:disabled {{ background: transparent; border: 1px solid transparent; }}
QToolButton#Send {{ background-color: {c["accent"]}; border: 1px solid {c["accent_pressed"]}; border-radius: 2px; padding: 7px; }}
QToolButton#Send:hover {{ background-color: {c["accent_hover"]}; }}
QToolButton#Send:disabled {{ background-color: {c["panel_bg_alt"]}; border: 1px solid {c["border"]}; }}
QToolButton#Nav {{ color: {c["muted_fg"]}; font-size: 8pt; padding: 4px 2px; border-radius: 0px; }}
QToolButton#Nav:checked {{ background-color: {c["panel_bg_alt"]}; color: {c["fg"]}; font-weight: bold; border: 1px solid {c["border"]}; border-top: 2px solid {c["accent"]}; }}

QListWidget {{ background-color: {c["bg"]}; border: none; outline: none; }}
QListWidget::item {{ border-radius: 0px; border-bottom: 1px solid {c["border"]}; margin: 0px; padding: 0px; }}
QListWidget::item:selected {{ background-color: {c["panel_bg_alt"]}; }}
QListWidget::item:hover:!selected {{ background-color: {c["row_hover"]}; }}

QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: {c["panel_bg_alt"]}; width: 12px; margin: 0; border-left: 1px solid {c["border"]}; }}
QScrollBar::handle:vertical {{ background: {c["border"]}; border-radius: 0px; min-height: 30px; margin: 1px; }}
QScrollBar::handle:vertical:hover {{ background: {c["muted_fg"]}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ background: {c["panel_bg_alt"]}; height: 12px; border-top: 1px solid {c["border"]}; }}
QScrollBar::handle:horizontal {{ background: {c["border"]}; border-radius: 0px; min-width: 30px; margin: 1px; }}

QTabWidget::pane {{ border: 1px solid {c["border"]}; border-radius: 0px; top: -1px; background: {c["panel_bg"]}; }}
QTabBar::tab {{ background: {c["panel_bg_alt"]}; color: {c["muted_fg"]}; padding: 6px 14px;
    border: 1px solid {c["border"]}; border-bottom: none; border-radius: 0px; margin-right: 2px; }}
QTabBar::tab:selected {{ background: {c["panel_bg"]}; color: {c["fg"]}; border-top: 2px solid {c["accent"]}; }}

QProgressBar {{ background-color: {c["panel_bg_alt"]}; border: 1px solid {c["border"]}; border-radius: 0px; height: 10px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {c["accent"]}; border-radius: 0px; }}

QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border-radius: 0px; border: 1px solid {c["muted_fg"]}; background: {c["panel_bg"]}; }}
QCheckBox::indicator:checked {{ background: {c["accent"]}; border: 1px solid {c["accent_pressed"]}; }}

QMenu {{ background-color: {c["panel_bg"]}; color: {c["fg"]}; border: 1px solid {c["muted_fg"]}; border-radius: 0px; padding: 2px; }}
QMenu::item {{ padding: 5px 22px; border-radius: 0px; }}
QMenu::item:selected {{ background-color: {c["accent"]}; color: {c["accent_text"]}; }}
QMenu::separator {{ height: 1px; background: {c["border"]}; margin: 3px 4px; }}
QToolTip {{ background-color: {c["panel_bg"]}; color: {c["fg"]}; border: 1px solid {c["muted_fg"]}; padding: 3px; border-radius: 0px; }}
QMessageBox {{ background-color: {c["bg"]}; }}
"""
