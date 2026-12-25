"""Configuration: environment-driven :mod:`settings` and per-account :mod:`preferences`."""

from .settings import ConfigError, Settings, configure, get_settings, reset_settings

__all__ = ["ConfigError", "Settings", "configure", "get_settings", "reset_settings"]
