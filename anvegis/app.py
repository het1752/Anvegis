"""Application bootstrap (composition root): configuration -> logging -> Qt -> engine -> window.

Run with ``python main.py`` or ``python -m anvegis``::

    python main.py                 # asks your name (last one pre-filled)
    python main.py --name Bob      # use a specific account name
    python main.py --name Bob --port 60002 --file-port 60003   # 2nd copy on the same PC
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtWidgets import QApplication, QMessageBox

from anvegis import APP_NAME, __version__
from anvegis.config.preferences import Preferences, load_last_name, save_last_name
from anvegis.config.settings import ConfigError, get_settings
from anvegis.domain.names import name_problem
from anvegis.engine import Engine
from anvegis.gui import theme
from anvegis.gui.bridge import Bridge
from anvegis.gui.dialogs.applock import UnlockDialog
from anvegis.gui.dialogs.welcome import WelcomeDialog
from anvegis.gui.icons import make_app_icon
from anvegis.gui.main_window import MainWindow
from anvegis.gui.splash import show_splash
from anvegis.logging_setup import setup_logging
from anvegis.network.netutil import PORT_MAX, PORT_MIN, valid_port
from anvegis.security.vault import Vault
from anvegis.storage.backup import apply_pending_restore

log = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_BAD_USAGE = 2


def _log_uncaught(exc_type, exc, tb) -> None:
    """Log exceptions raised inside Qt slots instead of letting PyQt5 abort the whole app."""
    log.critical("uncaught exception", exc_info=(exc_type, exc, tb))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="anvegis", description=f"{APP_NAME} - P2P LAN chat (PyQt5)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--name", help="Your display name (remembered for next time)")
    parser.add_argument("--port", type=int, help="TCP chat port (saved)")
    parser.add_argument("--file-port", type=int, help="TCP file-receive port (saved)")
    return parser


def _place_centered(window, center) -> None:
    """Put ``window`` centred on ``center`` (kept inside the screen) instead of letting the window
    manager drop it in a corner."""
    if center is None:
        return
    screen = QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()
    fg = window.frameGeometry()
    fg.moveCenter(center)
    if screen:
        area = screen.availableGeometry()
        fg.moveLeft(max(area.left(), min(fg.left(), area.right() - fg.width() + 1)))
        fg.moveTop(max(area.top(), min(fg.top(), area.bottom() - fg.height() + 1)))
    window.move(fg.topLeft())


def main(argv: Sequence[str] | None = None) -> int:
    """Start the application; returns the process exit code."""
    try:
        settings = get_settings()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        _app = QApplication.instance() or QApplication(sys.argv)  # keep a reference: the box needs a live app
        QMessageBox.critical(None, "Anvegis - configuration error", str(exc))
        return EXIT_BAD_USAGE
    setup_logging(settings.logging)
    sys.excepthook = _log_uncaught
    args = build_parser().parse_args(argv)

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv if argv is None else [sys.argv[0], *argv])
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)  # we quit explicitly (tray support)
    app.setWindowIcon(make_app_icon())
    theme.apply_theme(app, "dark")

    show_splash(settings)  # simple start-up screen; length = ANVEGIS_SPLASH_SECONDS (0 = off)

    restored = apply_pending_restore()  # a backup staged from Settings is applied before anything loads
    if restored:
        QMessageBox.information(
            None,
            "Backup restored",
            f"Your backup of '{restored}' was restored.\n\nOpen that account on the next screen.",
        )
        if not (args.name or "").strip():
            save_last_name(restored)

    # where the main window should appear: exactly where the splash / welcome screen was (screen centre)
    screen = QGuiApplication.primaryScreen()
    center = screen.availableGeometry().center() if screen else None

    name = (args.name or "").strip()
    if not name:
        # Always ask (last name pre-filled) so a 2nd copy on the same PC can simply type
        # another name - no command-line arguments needed.
        dlg = WelcomeDialog(default_name=load_last_name() or "")
        if not dlg.exec_():
            return EXIT_OK
        name = dlg.name
        center = dlg.frameGeometry().center()  # the main window opens right where this dialog was
    problem = name_problem(name, settings.limits.name_max)
    if problem:
        print(f"Invalid name: {problem}", file=sys.stderr)
        QMessageBox.warning(None, "Name not allowed", problem)
        return EXIT_BAD_USAGE
    save_last_name(name)

    prefs = Preferences(name, settings)
    theme.apply_theme(app, prefs["theme"])
    for flag, key, value in (("--port", "chat_port", args.port), ("--file-port", "file_port", args.file_port)):
        if value is None:
            continue
        if not valid_port(value):
            print(f"{flag} must be between {PORT_MIN} and {PORT_MAX}")
            return EXIT_BAD_USAGE
        prefs[key] = value
    if prefs["chat_port"] == prefs["file_port"]:
        QMessageBox.warning(None, "Ports", "Chat and file ports were identical - using the defaults.")
        prefs["chat_port"], prefs["file_port"] = settings.network.chat_port, settings.network.file_port
    prefs.save()

    vault = Vault(name)
    if vault.enabled:  # app lock is on for this account: nothing is loaded until the PIN is right
        unlock = UnlockDialog(vault, name)
        _place_centered(unlock, center)
        if not unlock.exec_():
            return EXIT_OK

    bridge = Bridge()
    engine = Engine(
        name,
        bridge,
        prefs["chat_port"],
        prefs["file_port"],
        receive_dir=prefs["receive_dir"] or None,
        profile={"full_name": prefs["full_name"], "dob": prefs["dob"], "bio": prefs["bio"], "avatar": prefs["avatar"]},
        settings=settings,
        vault=vault,
    )
    engine.blocked = set(prefs["blocked"])  # people I blocked
    engine.set_max_file_gb(prefs["max_file_gb"])  # largest file I accept (Settings > General)
    engine.set_auto_accept_files(prefs["auto_accept_files"])  # ask first (default) or accept automatically
    engine.set_probe(prefs["scan_subnets"], prefs["reach_networks"])  # only the networks the user added
    errors = engine.start()
    log.info("%s %s started as %r (chat %s, files %s)", APP_NAME, __version__, name, engine.chat_port, engine.file_port)

    window = MainWindow(engine, bridge, prefs, startup_errors=errors)
    _place_centered(window, center)
    window.show()
    return app.exec_()
