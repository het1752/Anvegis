"""Logging configuration: messages go to the console (stderr) only, driven by ``ANVEGIS_LOG_*`` settings.

Nothing is written to disk, so no log files are left behind on the computer.
"""

from __future__ import annotations

import logging

from anvegis.config.settings import LoggingSettings, get_settings

_FORMAT = "%(asctime)s %(levelname)-7s %(threadName)s %(name)s: %(message)s"
_configured = False


def setup_logging(cfg: LoggingSettings | None = None) -> None:
    """Install the console handler on the root logger (idempotent)."""
    global _configured
    if _configured:
        return
    cfg = cfg or get_settings().logging
    root = logging.getLogger()
    root.setLevel(cfg.level)
    if cfg.console:
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(console)
    _configured = True
