"""Typed, validated, environment-driven configuration.

Every tunable number in Anvegis (ports, timeouts, intervals, sizes, limits, UI
timings) lives here, grouped into small frozen dataclasses. Values come from,
in increasing priority:

1. the ``.env`` file (see :func:`find_dotenv`),
2. real process environment variables (always win).

This file declares WHAT can be configured (name, type, allowed range) but holds NO default values: every
setting must be present in ``.env``, otherwise start-up stops with a message that lists what is missing.

Nothing else in the code base hard-codes such a number - code reads
``get_settings().<group>.<field>`` (or receives a :class:`Settings` instance).
The value of every setting (with its allowed range) is in the project's ``.env`` file.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, get_type_hints

__all__ = [
    "ConfigError",
    "Settings",
    "NetworkSettings",
    "TransferSettings",
    "SecuritySettings",
    "LimitSettings",
    "StorageSettings",
    "UiSettings",
    "LoggingSettings",
    "get_settings",
    "configure",
    "reset_settings",
    "load_dotenv",
    "find_dotenv",
    "iter_fields",
]

ENV_PREFIX = "ANVEGIS_"
DOTENV_POINTER = "ANVEGIS_ENV_FILE"


class ConfigError(ValueError):
    """Raised when an environment variable is malformed or out of range."""


def _v(
    env: str,
    doc: str,
    *,
    min: Any = None,
    max: Any = None,
    choices: tuple[str, ...] | None = None,
    unit: str = "",
) -> Any:
    """Declare one setting: env var name + documentation + bounds. There is NO default here: the value must
    come from the ``.env`` file (or a real environment variable)."""
    return field(metadata={"env": env, "doc": doc, "min": min, "max": max, "choices": choices, "unit": unit})


# ----------------------------------------------------------------------------
# Sections
# ----------------------------------------------------------------------------
@dataclass(frozen=True)
class NetworkSettings:
    """Sockets, discovery, live links and presence timing."""

    bind_host: str = _v("ANVEGIS_BIND_HOST", "Interface the TCP listeners bind to.")
    chat_port: int = _v(
        "ANVEGIS_CHAT_PORT",
        "Default TCP port for chat messages (per-account value in Settings overrides it).",
        min=1024,
        max=65535,
    )
    file_port: int = _v(
        "ANVEGIS_FILE_PORT",
        "Default TCP port for incoming files (per-account value in Settings overrides it).",
        min=1024,
        max=65535,
    )
    discovery_port: int = _v(
        "ANVEGIS_DISCOVERY_PORT",
        "UDP port for LAN discovery. Must be identical on every machine.",
        min=1024,
        max=65535,
    )
    broadcast_interval: float = _v(
        "ANVEGIS_BROADCAST_INTERVAL_S", "Seconds between discovery announcements.", min=0.5, max=60, unit="s"
    )
    buddy_timeout: float = _v(
        "ANVEGIS_BUDDY_TIMEOUT_S",
        "A peer not heard on UDP for this long (and without a live link) is offline.",
        min=2,
        max=300,
        unit="s",
    )
    discovery_poll_timeout: float = _v(
        "ANVEGIS_DISCOVERY_POLL_TIMEOUT_S",
        "Receive timeout of the discovery socket (how fast it notices shutdown).",
        min=0.1,
        max=10,
        unit="s",
    )
    chat_connect_timeout: float = _v(
        "ANVEGIS_CHAT_CONNECT_TIMEOUT_S", "TCP connect timeout when dialling a chat link.", min=0.5, max=60, unit="s"
    )
    file_connect_timeout: float = _v(
        "ANVEGIS_FILE_CONNECT_TIMEOUT_S", "TCP connect timeout when sending a file.", min=0.5, max=60, unit="s"
    )
    handshake_timeout: float = _v(
        "ANVEGIS_HANDSHAKE_TIMEOUT_S",
        "Time a peer gets to finish the ML-KEM / ML-DSA handshake.",
        min=1,
        max=120,
        unit="s",
    )
    listen_backlog: int = _v(
        "ANVEGIS_LISTEN_BACKLOG", "Pending-connection queue length of the TCP listeners.", min=1, max=4096
    )
    accept_retry_delay: float = _v(
        "ANVEGIS_ACCEPT_RETRY_DELAY_S",
        "Pause before retrying after a transient accept() error.",
        min=0.01,
        max=10,
        unit="s",
    )
    link_ping_interval: float = _v(
        "ANVEGIS_LINK_PING_INTERVAL_S",
        "Idle seconds before a keep-alive PING is sent on a link.",
        min=0.5,
        max=120,
        unit="s",
    )
    link_timeout: float = _v(
        "ANVEGIS_LINK_TIMEOUT_S",
        "A link silent for this long is considered dead and closed.",
        min=2,
        max=600,
        unit="s",
    )
    maintenance_tick: float = _v(
        "ANVEGIS_MAINTENANCE_TICK_S", "Period of the presence / ping / auto-dial loop.", min=0.1, max=30, unit="s"
    )
    autodial_retry_interval: float = _v(
        "ANVEGIS_AUTODIAL_RETRY_S",
        "Minimum seconds between automatic dial attempts to the same peer.",
        min=1,
        max=300,
        unit="s",
    )
    max_frame_bytes: int = _v(
        "ANVEGIS_MAX_FRAME_BYTES",
        "Largest accepted wire frame (DoS guard).",
        min=65536,
        max=1 << 30,
        unit="bytes",
    )
    handshake_max_frame_bytes: int = _v(
        "ANVEGIS_HANDSHAKE_MAX_FRAME_BYTES",
        "Largest frame accepted BEFORE the peer is authenticated (real handshake messages are ~25 KB).",
        min=4096,
        max=1 << 20,
        unit="bytes",
    )
    max_pending_handshakes: int = _v(
        "ANVEGIS_MAX_PENDING_HANDSHAKES",
        "Connections that may be in the middle of a handshake at the same time (all peers together).",
        min=1,
        max=4096,
    )
    max_pending_per_ip: int = _v(
        "ANVEGIS_MAX_PENDING_PER_IP",
        "Handshakes in progress / file receives running at the same time from ONE address "
        "(this PC's own loopback address is exempt).",
        min=1,
        max=256,
    )
    allow_public_ips: bool = _v(
        "ANVEGIS_ALLOW_PUBLIC_IPS",
        "false = talk only to private / LAN / VPN addresses; true = also accept peers from any address.",
    )
    probe_enabled: bool = _v(
        "ANVEGIS_PROBE_ENABLED",
        "Default of the per-account switch 'search the networks I added' (Settings > Network). Keep it false: nothing is "
        "searched until the user adds a private network or address, which also needs this switch on for that account.",
    )
    probe_rate_pps: int = _v(
        "ANVEGIS_PROBE_RATE_PPS",
        "Direct packets per second while searching the networks the user added (small, ~80 bytes each). Lower = gentler on the network.",
        min=10,
        max=5000,
    )
    probe_preferred_repeat: int = _v(
        "ANVEGIS_PROBE_PREFERRED_REPEAT_S",
        "Search the PREFERRED networks (starred in Settings > Network) again this often (0 = only after start and when your IP changes).",
        min=0,
        max=86400,
        unit="s",
    )
    probe_repeat: int = _v(
        "ANVEGIS_PROBE_REPEAT_S",
        "Search all the networks the user added again this often (0 = only after start and when your IP changes).",
        min=0,
        max=86400,
        unit="s",
    )
    known_probe_interval: float = _v(
        "ANVEGIS_KNOWN_PROBE_INTERVAL_S",
        "How often a remembered contact that is offline is checked directly at its last known address.",
        min=5,
        max=3600,
        unit="s",
    )
    probe_reply_per_s: int = _v(
        "ANVEGIS_PROBE_REPLY_PER_S",
        "Most direct answers (full announcements) sent per second to strangers who probe this PC.",
        min=1,
        max=1000,
    )
    gossip_max_hints: int = _v(
        "ANVEGIS_GOSSIP_MAX_HINTS",
        "Most IP addresses of other people sent to / accepted from one contact in one go (0 = do not share addresses).",
        min=0,
        max=2000,
    )
    gossip_interval: float = _v(
        "ANVEGIS_GOSSIP_INTERVAL_S",
        "How often addresses of other people are shared over live links (they spread the network to everybody).",
        min=10,
        max=3600,
        unit="s",
    )
    max_auto_links: int = _v(
        "ANVEGIS_MAX_AUTO_LINKS",
        "Most live links opened automatically. More are opened on demand when you chat / send (0 = no limit).",
        min=0,
        max=10000,
    )


@dataclass(frozen=True)
class TransferSettings:
    """Chunk-verified file transfer."""

    chunk_size: int = _v(
        "ANVEGIS_FILE_CHUNK_SIZE",
        "Bytes per chunk (each chunk carries its own SHA-256).",
        min=1024,
        max=4 * 1024 * 1024,
        unit="bytes",
    )
    chunk_size_min: int = _v(
        "ANVEGIS_FILE_CHUNK_MIN",
        "Smallest chunk size a receiver accepts from a sender.",
        min=256,
        max=1 << 20,
        unit="bytes",
    )
    chunk_size_max: int = _v(
        "ANVEGIS_FILE_CHUNK_MAX",
        "Largest chunk size a receiver accepts from a sender.",
        min=1024,
        max=64 * 1024 * 1024,
        unit="bytes",
    )
    window: int = _v("ANVEGIS_FILE_WINDOW", "Chunks in flight before the sender waits for ACKs.", min=1, max=4096)
    chunk_retries: int = _v(
        "ANVEGIS_FILE_CHUNK_RETRIES",
        "Times a chunk failing verification is re-sent before the transfer fails.",
        min=0,
        max=20,
    )
    utilization: float = _v(
        "ANVEGIS_FILE_UTILIZATION",
        "Fraction of the measured link throughput the sender uses (1.0 = no throttle).",
        min=0.05,
        max=1.0,
    )
    throttle_samples: int = _v(
        "ANVEGIS_FILE_THROTTLE_SAMPLES", "Recent chunk timings averaged for throttling.", min=1, max=100
    )
    io_timeout: float = _v(
        "ANVEGIS_FILE_IO_TIMEOUT_S", "Socket timeout during a file transfer.", min=1, max=3600, unit="s"
    )
    final_ack_timeout: float = _v(
        "ANVEGIS_FILE_FINAL_ACK_TIMEOUT_S",
        "How long the sender waits for the receiver's whole-file verdict.",
        min=1,
        max=3600,
        unit="s",
    )
    disk_reserve_mb: int = _v(
        "ANVEGIS_FILE_DISK_RESERVE_MB",
        "Free disk space that must remain after a file is received.",
        min=0,
        max=1 << 20,
        unit="MiB",
    )
    max_file_gb: float = _v(
        "ANVEGIS_FILE_MAX_SIZE_GB",
        "Largest single file this PC accepts (per-account value in Settings overrides it).",
        min=0.001,
        max=100000,
        unit="GB",
    )
    verify_block_size: int = _v(
        "ANVEGIS_FILE_VERIFY_BLOCK_BYTES",
        "Read block size for whole-file SHA-256 verification.",
        min=4096,
        max=64 * 1024 * 1024,
        unit="bytes",
    )
    window_wait_interval: float = _v(
        "ANVEGIS_FILE_WINDOW_WAIT_S",
        "Sender poll period while the in-flight window is full.",
        min=0.01,
        max=5,
        unit="s",
    )
    ack_poll_interval: float = _v(
        "ANVEGIS_FILE_ACK_POLL_S",
        "Poll period while waiting for the receiver's final verdict.",
        min=0.01,
        max=5,
        unit="s",
    )
    progress_interval: float = _v(
        "ANVEGIS_FILE_PROGRESS_INTERVAL_S", "Minimum seconds between progress events.", min=0.01, max=5, unit="s"
    )


@dataclass(frozen=True)
class SecuritySettings:
    """Identity-key lifecycle."""

    identity_rotate_after_days: int = _v(
        "ANVEGIS_IDENTITY_ROTATE_AFTER_DAYS",
        "Age after which the ML-DSA identity key is rotated automatically.",
        min=1,
        max=3650,
        unit="days",
    )
    identity_grace_period_days: int = _v(
        "ANVEGIS_IDENTITY_GRACE_DAYS",
        "How long the previous key's continuity proof keeps being announced.",
        min=1,
        max=365,
        unit="days",
    )


@dataclass(frozen=True)
class LimitSettings:
    """Size limits, enforced on everything received from the network."""

    name_max: int = _v("ANVEGIS_NAME_MAX", "Max length of an account name / full name.", min=8, max=256)
    dob_max: int = _v("ANVEGIS_DOB_MAX", "Max length of the date-of-birth string (ISO date).", min=10, max=32)
    bio_max: int = _v("ANVEGIS_BIO_MAX", "Max length of the bio / quote.", min=50, max=5000)
    message_max_chars: int = _v(
        "ANVEGIS_MESSAGE_MAX_CHARS",
        "Longest text message in characters (same as WhatsApp: 65536). Longer ones are not sent and are ignored when received.",
        min=100,
        max=1000000,
    )
    avatar_max_bytes: int = _v(
        "ANVEGIS_AVATAR_MAX_BYTES",
        "Largest profile / group photo (a JPEG of at most 480 px) that is sent to others.",
        min=2000,
        max=500000,
        unit="bytes",
    )
    status_text_max: int = _v("ANVEGIS_STATUS_TEXT_MAX", "Max length of the custom status text.", min=10, max=200)
    status_emoji_max: int = _v("ANVEGIS_STATUS_EMOJI_MAX", "Max length of the status emoji field.", min=1, max=16)
    message_id_max: int = _v(
        "ANVEGIS_MESSAGE_ID_MAX", "Max length of a message / file id accepted from a peer.", min=8, max=128
    )
    edit_window_minutes: int = _v(
        "ANVEGIS_EDIT_WINDOW_MINUTES",
        "How long after sending you may still edit a message (0 = no time limit).",
        min=0,
        max=100000,
        unit="min",
    )
    receipt_batch_size: int = _v("ANVEGIS_RECEIPT_BATCH", "Message ids per read-receipt frame.", min=1, max=5000)
    receipt_max_ids: int = _v(
        "ANVEGIS_RECEIPT_MAX_IDS", "Max ids honoured from a single incoming read receipt.", min=1, max=100000
    )


@dataclass(frozen=True)
class StorageSettings:
    """Where data lives and how history is written."""

    data_dir: str = _v("ANVEGIS_DATA_DIR", "Root data folder. Empty = ~/Anvegis (Linux/macOS) or Documents\\Anvegis (Windows).")
    history_flush_interval: float = _v(
        "ANVEGIS_HISTORY_FLUSH_S",
        "Debounce period of history writes (receipts arrive in bursts).",
        min=0.05,
        max=30,
        unit="s",
    )
    history_compress_level: int = _v(
        "ANVEGIS_HISTORY_COMPRESS_LEVEL", "zlib level (1-9) used before history is encrypted.", min=1, max=9
    )


@dataclass(frozen=True)
class UiSettings:
    """Interface behaviour (colours and layout live in ``anvegis/gui/theme``)."""

    theme: str = _v("ANVEGIS_THEME", "Default theme for new accounts.", choices=("dark", "light"))
    notifications: bool = _v("ANVEGIS_NOTIFICATIONS", "Default for desktop notifications on new accounts.")
    minimize_to_tray: bool = _v(
        "ANVEGIS_MINIMIZE_TO_TRAY", "Default for keeping the app in the tray when the window is closed."
    )
    splash_seconds: float = _v(
        "ANVEGIS_SPLASH_SECONDS",
        "How long the simple Anvegis start-up screen is shown (0 = skip it). Click or press a key to skip early.",
        min=0,
        max=30,
        unit="s",
    )
    history_page_size: int = _v(
        "ANVEGIS_HISTORY_PAGE_SIZE",
        "Messages rendered per page in a chat (older ones load on demand).",
        min=20,
        max=10000,
    )
    typing_expire_ms: int = _v(
        "ANVEGIS_TYPING_EXPIRE_MS",
        "Hide a peer's 'typing...' after this long without an update.",
        min=500,
        max=60000,
        unit="ms",
    )
    typing_idle_ms: int = _v(
        "ANVEGIS_TYPING_IDLE_MS",
        "Stop announcing 'typing...' after this long without keystrokes.",
        min=500,
        max=60000,
        unit="ms",
    )
    typing_throttle_s: float = _v(
        "ANVEGIS_TYPING_THROTTLE_S", "Minimum seconds between 'typing...' announcements.", min=0.2, max=30, unit="s"
    )
    min_progress_visible_s: float = _v(
        "ANVEGIS_MIN_PROGRESS_VISIBLE_S",
        "A transfer progress bar stays visible at least this long.",
        min=0,
        max=10,
        unit="s",
    )
    buddy_refresh_debounce_ms: int = _v(
        "ANVEGIS_BUDDY_REFRESH_MS", "Coalescing window for contact-list redraws.", min=0, max=2000, unit="ms"
    )
    chats_refresh_debounce_ms: int = _v(
        "ANVEGIS_CHATS_REFRESH_MS", "Coalescing window for chat-list redraws.", min=0, max=2000, unit="ms"
    )
    ui_tick_ms: int = _v(
        "ANVEGIS_UI_TICK_MS",
        "Period of the low-frequency UI refresh (status bar IP, last-seen).",
        min=250,
        max=60000,
        unit="ms",
    )
    status_flash_ms: int = _v(
        "ANVEGIS_STATUS_FLASH_MS", "How long a transient status-bar message stays.", min=500, max=60000, unit="ms"
    )
    alert_flash_ms: int = _v(
        "ANVEGIS_ALERT_FLASH_MS",
        "How long a security alert stays in the status bar.",
        min=500,
        max=120000,
        unit="ms",
    )
    notification_ms: int = _v("ANVEGIS_NOTIFICATION_MS", "Tray notification display time.", min=500, max=60000, unit="ms")
    typing_refresh_margin_ms: int = _v(
        "ANVEGIS_TYPING_REFRESH_MARGIN_MS",
        "Extra delay before redrawing lists after a typing indicator expires.",
        min=0,
        max=5000,
        unit="ms",
    )
    startup_dialog_delay_ms: int = _v(
        "ANVEGIS_STARTUP_DIALOG_DELAY_MS",
        "Delay before the 'port in use' dialog appears at startup.",
        min=0,
        max=10000,
        unit="ms",
    )
    group_refresh_delay_ms: int = _v(
        "ANVEGIS_GROUP_REFRESH_DELAY_MS",
        "Delay before the group list refreshes after creating a group.",
        min=0,
        max=10000,
        unit="ms",
    )
    tray_hint_ms: int = _v(
        "ANVEGIS_TRAY_HINT_MS",
        "Display time of the 'still running in the tray' hint.",
        min=500,
        max=60000,
        unit="ms",
    )
    bubble_max_width_ratio: float = _v(
        "ANVEGIS_BUBBLE_MAX_WIDTH", "Max chat-bubble width as a fraction of the chat area.", min=0.3, max=1.0
    )


@dataclass(frozen=True)
class LoggingSettings:
    """Diagnostics (console only; no log file is ever written)."""

    level: str = _v("ANVEGIS_LOG_LEVEL", "Root log level.", choices=("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"))
    console: bool = _v("ANVEGIS_LOG_CONSOLE", "Also log to stderr.")


@dataclass(frozen=True)
class Settings:
    """Root settings object. Immutable; build with :meth:`Settings.load`."""

    network: NetworkSettings
    transfer: TransferSettings
    security: SecuritySettings
    limits: LimitSettings
    storage: StorageSettings
    ui: UiSettings
    logging: LoggingSettings

    @classmethod
    def load(
        cls, environ: Mapping[str, str] | None = None, *, dotenv: bool = True, dotenv_path: Path | None = None
    ) -> Settings:
        """Build settings from the ``.env`` file overlaid by ``environ`` (default ``os.environ``).

        There are no built-in defaults: a setting that is in neither raises :class:`ConfigError`.
        """
        env: dict = {}
        if dotenv:
            path = dotenv_path or find_dotenv()
            if path is None or not Path(path).is_file():
                raise ConfigError(
                    "The .env file was not found. Anvegis has no built-in defaults: put the .env file next to "
                    "main.py (or set ANVEGIS_ENV_FILE to its path)."
                )
            env.update(load_dotenv(path))
        env.update(os.environ if environ is None else environ)
        hints = get_type_hints(cls)
        missing: list = []
        parts = {section.name: _build_section(hints[section.name], env, missing) for section in fields(cls)}
        if missing:
            raise ConfigError("These settings are missing in .env (add each as NAME=value): " + ", ".join(missing))
        settings = cls(**parts)
        settings._validate()
        return settings

    def _validate(self) -> None:
        n, t = self.network, self.transfer
        if n.chat_port == n.file_port:
            raise ConfigError("ANVEGIS_CHAT_PORT and ANVEGIS_FILE_PORT must be different.")
        if n.link_timeout <= n.link_ping_interval:
            raise ConfigError("ANVEGIS_LINK_TIMEOUT_S must be larger than ANVEGIS_LINK_PING_INTERVAL_S.")
        if n.buddy_timeout <= n.broadcast_interval:
            raise ConfigError("ANVEGIS_BUDDY_TIMEOUT_S must be larger than ANVEGIS_BROADCAST_INTERVAL_S.")
        if not (t.chunk_size_min <= t.chunk_size <= t.chunk_size_max):
            raise ConfigError("ANVEGIS_FILE_CHUNK_SIZE must lie within ANVEGIS_FILE_CHUNK_MIN..ANVEGIS_FILE_CHUNK_MAX.")


# ----------------------------------------------------------------------------
# Parsing helpers
# ----------------------------------------------------------------------------
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _coerce(raw: str, kind: str, meta: Mapping[str, Any]) -> Any:
    """Convert the text of one setting to its declared type (``kind``: bool / int / float / str)."""
    name = meta["env"]
    raw = raw.strip()
    try:
        if kind == "bool":
            low = raw.lower()
            if low in _TRUE:
                return True
            if low in _FALSE:
                return False
            raise ValueError("expected true/false")
        if kind == "int":
            value: Any = int(raw, 0) if raw.lower().startswith(("0x", "0b", "0o")) else int(raw)
        elif kind == "float":
            value = float(raw)
        else:
            value = raw
    except ValueError as exc:
        raise ConfigError(f"{name}={raw!r} is not a valid {kind} ({exc}).") from None
    if meta.get("choices"):
        value = value.upper() if name == "ANVEGIS_LOG_LEVEL" else value.lower()
        if value not in meta["choices"]:
            raise ConfigError(f"{name}={raw!r} must be one of: {', '.join(meta['choices'])}.")
    if not isinstance(value, str):
        if meta.get("min") is not None and value < meta["min"]:
            raise ConfigError(f"{name}={value} is below the minimum {meta['min']}.")
        if meta.get("max") is not None and value > meta["max"]:
            raise ConfigError(f"{name}={value} is above the maximum {meta['max']}.")
    return value


def _build_section(section_cls: Any, env: Mapping[str, str], missing: list) -> Any:
    """Build one settings group from ``env``; names of absent settings are appended to ``missing``."""
    kwargs = {}
    kinds = get_type_hints(section_cls)
    for f in fields(section_cls):
        name = f.metadata["env"]
        raw = env.get(name)
        kind = kinds[f.name].__name__
        # an empty text is a real value only for text settings (e.g. ANVEGIS_DATA_DIR= means "the usual folder")
        if raw is None or (raw.strip() == "" and kind != "str"):
            missing.append(name)
        else:
            kwargs[f.name] = _coerce(raw, kind, f.metadata)
    return section_cls(**kwargs) if len(kwargs) == len(fields(section_cls)) else None


def iter_fields() -> Iterator[tuple[str, str, Any]]:
    """Yield ``(section_name, section_doc, field)`` for every setting (used by the docs generator)."""
    hints = get_type_hints(Settings)
    for section in fields(Settings):
        cls = hints[section.name]
        doc = (cls.__doc__ or "").strip()
        for f in fields(cls):
            yield section.name, doc, f


# ----------------------------------------------------------------------------
# .env handling (tiny, dependency-free)
# ----------------------------------------------------------------------------
def load_dotenv(path: Path) -> dict:
    """Parse a ``KEY=VALUE`` file. Supports ``#`` comments, ``export`` and quoted values."""
    values: dict = {}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :]
        key, _, val = line.partition("=")
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        elif " #" in val:
            val = val.split(" #", 1)[0].rstrip()
        values[key.strip()] = val
    return values


def find_dotenv() -> Path | None:
    """``$ANVEGIS_ENV_FILE``, else ``./.env``, else ``<project root>/.env``."""
    explicit = os.environ.get(DOTENV_POINTER)
    if explicit:
        return Path(explicit).expanduser()
    for candidate in (Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"):
        if candidate.is_file():
            return candidate
    return None


# ----------------------------------------------------------------------------
# Process-wide accessor
# ----------------------------------------------------------------------------
_current: Settings | None = None


def get_settings() -> Settings:
    """Return the process-wide settings, loading them on first use."""
    global _current
    if _current is None:
        _current = Settings.load()
    return _current


def configure(settings: Settings) -> None:
    """Install ``settings`` as the process-wide instance (used by tests / embedding)."""
    global _current
    _current = settings


def reset_settings() -> None:
    """Forget the cached settings so the next :func:`get_settings` re-reads the environment."""
    global _current
    _current = None
