"""The :class:`Engine`: composition of the engine mixins plus the shared state they use."""

from __future__ import annotations

import os
import threading
import time

from anvegis.config.settings import Settings, get_settings
from anvegis.domain.profile import sanitize_profile
from anvegis.domain.status import DEFAULT_STATUS_EMOJI, DEFAULT_STATUS_TEXT
from anvegis.network.netutil import get_local_ip
from anvegis.security.identity import Identity
from anvegis.security.vault import SECRET_HISTORY, SECRET_IDENTITY, Vault, VaultError, shred_file
from anvegis.storage.backup import purge_plain_keys_in_safety_copies
from anvegis.storage.chat_settings import ChatSettingsStore
from anvegis.storage.groups import GroupStore
from anvegis.storage.history import HistoryStore
from anvegis.storage.paths import get_receive_dir
from anvegis.storage.peers import PeerCache
from anvegis.storage.trust import TrustStore

from .discovery import DiscoveryMixin
from .tables import BuddyTable
from .events import EngineEvents, ShutdownGuard
from .pool import BackgroundPool
from .files import FileTransferMixin
from .groups import GroupMixin
from .handles import HandleMixin
from .lifecycle import LifecycleMixin
from .links import LinkMixin
from .messaging import MessagingMixin
from .presence import PresenceMixin
from .profile import ProfileMixin
from .reach import ReachMixin
from .trust import TrustMixin


class Engine(
    LifecycleMixin,
    DiscoveryMixin,
    PresenceMixin,
    LinkMixin,
    MessagingMixin,
    FileTransferMixin,
    GroupMixin,
    ProfileMixin,
    ReachMixin,
    TrustMixin,
    HandleMixin,
):
    """Serverless LAN messaging engine.

    Args:
        name: this account's name (identity, history and groups are stored per name).
        bridge: event sink (see :class:`anvegis.engine.events.EngineEvents`).
        chat_port / file_port: TCP ports; default to the configured values.
        receive_dir: where received files are saved; default ``<data dir>/Received Files``.
        profile: initial profile dict (``full_name``, ``dob``, ``bio``).
        settings: configuration; default is the process-wide :func:`get_settings`.
        vault: this account's app lock (see :mod:`anvegis.security.vault`); it must already be unlocked if
            app lock is on. Default: the account's own vault.
    """

    BG_WORKERS = 48  # threads for short background jobs

    def __init__(
        self,
        name: str,
        bridge: EngineEvents,
        chat_port: int | None = None,
        file_port: int | None = None,
        receive_dir: str | None = None,
        profile: dict | None = None,
        settings: Settings | None = None,
        vault: Vault | None = None,
    ):
        self.cfg = settings or get_settings()
        self._max_frame = self.cfg.network.max_frame_bytes
        self.my_name = name
        self.chat_port = chat_port if chat_port is not None else self.cfg.network.chat_port
        self.file_port = file_port if file_port is not None else self.cfg.network.file_port
        self._stop = threading.Event()
        self.bridge = ShutdownGuard(bridge, self._stop)  # no events after shutdown()

        self.receive_dir = receive_dir or get_receive_dir()
        os.makedirs(self.receive_dir, exist_ok=True)

        self.local_ip = get_local_ip()
        self.my_status_emoji = DEFAULT_STATUS_EMOJI
        self.my_status_text = DEFAULT_STATUS_TEXT
        self.my_profile = sanitize_profile(profile, self.cfg.limits)

        self.vault = vault if vault is not None else Vault(name)
        if self.vault.enabled and not self.vault.unlocked:
            raise VaultError("App lock is on for this account: unlock it before starting the engine.")
        self.identity = Identity(name, self.cfg, self.vault)
        if self.identity.rotate_if_due():
            self.bridge.error.emit(
                f"Your identity key rotated (routine, every {self.cfg.security.identity_rotate_after_days} days)."
            )

        # contact handle -> {"ip","port","file_port","last_seen","online","status_emoji","status_text",
        #          "identity_pub","udp_seen"}
        self.buddies: BuddyTable = BuddyTable()  # (a dict that also indexes handles by account name)
        self.buddies_lock = threading.Lock()
        # contact handle allocation (see engine/handles.py): lock order is _handle_lock -> buddies_lock -> trust lock
        self._handle_lock = threading.RLock()
        self.peer_profiles: dict = {}  # contact handle -> sanitized profile dict

        self.active: dict = {}  # contact handle -> Link
        self.active_lock = threading.Lock()
        self._connect_locks: dict = {}
        self._outbox_locks: dict = {}
        self._misc_lock = threading.Lock()
        self._last_dial: dict = {}  # name -> last auto-connect attempt time

        self.viewing: set = set()  # conversation keys whose window is open and visible
        self._pool = BackgroundPool(self.BG_WORKERS, self._stop)  # outbox flushes / group updates (no thread per job)
        # offline outbox: which of MY messages are still undelivered, per contact (see engine/messaging.py)
        self._ox: dict = {}  # contact -> {conversation key: set of message ids}
        self._ox_indexed: set = set()  # conversation keys whose history was scanned for undelivered messages
        self._ox_names: set = set()  # contacts whose groups were scanned
        self._ox_lock = threading.Lock()
        self._gp_cache: dict = {}  # group id -> (cache key, wire payload dict, serialized bytes)
        self._gp_lock = threading.Lock()
        self._rc_pending: set = set()  # group conversations with a receipt update waiting to be shown
        self._rc_lock = threading.Lock()
        self._pub_epoch = 0  # +1 when a contact's announced / pinned key changes
        self._hb_pubs: dict = {}  # handle -> the key last seen for it (to notice a CHANGE)

        self._servers: dict = {}  # "chat" / "file" -> listening socket
        self._servers_lock = threading.Lock()
        self._wake = threading.Event()  # wakes the broadcaster for an immediate announce
        # reaching other subnets (engine/reach.py + the direct packets in engine/discovery.py)
        self._udp_out = None  # one shared UDP socket for direct (unicast) packets
        self._udp_out_lock = threading.Lock()
        self._reply_lock = threading.Lock()
        self._reply_last: dict = {}  # ip -> last time a direct full announcement was sent to it
        self._reply_window = [0, 0]  # [second, direct answers sent in that second]
        self._pubh_memo: dict = {}  # identity key bytes -> 16-char key hash
        self._hb_index: dict = {}  # 16-char key hash -> contact handle (heartbeats are matched without a scan)
        self._hb_built = -1e9
        self._reach_wake = threading.Event()  # wakes the reach loop (scan now / settings changed)
        self._scan_requested = False
        self._scan_state = {"active": False, "sent": 0, "total": 0, "found_before": 0}
        self._hint_last: dict = {}  # contact -> last time I accepted a list of addresses from them
        # address directory (engine/reach.py): OFF unless this PC is set up to serve one (ANVEGIS_DIRECTORY_SERVE)
        self.directory_serve = os.environ.get("ANVEGIS_DIRECTORY_SERVE", "").strip().lower() in ("1", "true", "yes", "on")
        self._dir_peers: set = set()  # contacts that said they serve a directory
        self._dir_asked: dict = {}  # contact -> [time of my last request, pages taken, next offset]
        self._dir_req_last: dict = {}  # contact -> last time I answered a request from them
        self._dir_cache = (0.0, [])  # (built at, sorted addresses I would serve)
        self.probe_enabled = self.cfg.network.probe_enabled  # per-account preference overrides these (set_probe)
        self.reach_entries = []  # the networks / addresses the USER added (empty = nothing is searched)
        self._reach_nets = ()  # the same as parsed networks: ((IPv4Network, preferred), ...)
        self._cancel_events: dict = {}  # peer name -> set of threading.Event (active sends)
        self._cancel_lock = threading.Lock()

        # abuse guards (see lifecycle._accept_loop / links._incoming_handshake)
        self._hs_lock = threading.Lock()
        self._hs_conns: dict = {}  # id(conn) -> ip, for connections that are in the middle of a handshake
        self._hs_by_ip: dict = {}  # ip -> number of handshakes in progress
        self._recv_by_ip: dict = {}  # ip -> number of file receives in progress
        self._alert_last: dict = {}  # throttle key -> last time that alert was shown
        self._alert_lock = threading.Lock()
        self._kc_last: dict = {}  # name -> last time a "key changed" dialog was raised for it
        self._kc_global_last = 0.0
        self._recv_reserved = 0  # bytes promised to file receives that are still running
        self.max_file_bytes = int(self.cfg.transfer.max_file_gb * 1024**3)  # largest file I accept
        # Incoming files: accept automatically (default) or ask before saving (Settings > General).
        self.auto_accept_files = True
        self._offers: dict = {}  # request id -> [threading.Event, answer] of offers waiting for the user
        self._offers_lock = threading.Lock()
        self._resending: set = set()  # ids of queued files that are being (re)sent right now: one at a time each
        self._resending_lock = threading.Lock()
        self._unanswered: set = set()  # ids of files whose receiver did not answer the prompt (kept queued)

        self.history = HistoryStore(name, self.cfg, self.vault)
        self.chat_settings = ChatSettingsStore(name)
        self.history.ttl_for = self.chat_settings.ttl  # new messages get their lifetime from the chat's timer
        # a history file that cannot be read is set aside, never overwritten - and the user is told
        self.history.on_problem = lambda msg: self.bridge.security_alert.emit(msg)
        self.blocked: set = set()  # people I blocked: no links, no files, no messages (set from the preferences)
        self._gfile_inflight: set = set()  # (entry id, member) group-file sends running right now
        self.groups = GroupStore(name)
        self._peer_cache = PeerCache(name)
        self.trust = TrustStore(name)  # pinned peer identity keys (survives restarts)
        for problem in (self.trust.load_problem, self._peer_cache.load_problem):
            if problem:
                self.bridge.security_alert.emit(problem)
        # contact cache is written in the background, a moment after the last change (see engine/profile.py)
        self._peers_dirty = threading.Event()
        self._peers_writer = None
        self._peers_lock = threading.Lock()

        self._migrate_legacy_group_history_files()
        self._load_peers()
        self._load_known_contacts_as_offline()

    # ------------------------------------------------------------------
    # app lock (optional, per account)
    # ------------------------------------------------------------------
    def app_lock_enabled(self) -> bool:
        return self.vault.enabled

    def enable_app_lock(self, pin: str) -> None:
        """Encrypt the identity key and the history key under ``pin`` and wipe the plain key files."""
        if self.vault.enabled:
            raise VaultError("App lock is already on.")
        self.history.flush()
        self.vault.enable(pin, {SECRET_IDENTITY: self.identity.seed_bytes(), SECRET_HISTORY: self.history.key})
        self.identity.attach_vault(self.vault)  # wipes identity.key
        shred_file(self.history.key_file_path())  # wipes _local.key
        purge_plain_keys_in_safety_copies(self.my_name)  # old restore safety copies must not keep plain keys

    def change_app_lock_pin(self, old_pin: str, new_pin: str) -> None:
        self.vault.change_pin(old_pin, new_pin)

    def disable_app_lock(self, pin: str) -> None:
        """Verify the PIN, write the keys back as plain files, then remove the vault."""
        self.vault.read_for_disable(pin)  # raises VaultError on a wrong PIN
        self.history.write_plain_key()
        self.identity.detach_vault()
        self.vault.remove()

    # ------------------------------------------------------------------
    # limits chosen by the user
    # ------------------------------------------------------------------
    def set_max_file_gb(self, gb: float) -> None:
        """Largest single file I accept from anybody (Settings > General). Applies to the next offer."""
        try:
            self.max_file_bytes = max(1, int(float(gb) * 1024**3))
        except (TypeError, ValueError, OverflowError):
            pass

    def set_auto_accept_files(self, auto: bool) -> None:
        """True (default): save every incoming file without asking. False: ask for each one. Applies to the next offer."""
        self.auto_accept_files = bool(auto)

    # ------------------------------------------------------------------
    # abuse guards
    # ------------------------------------------------------------------
    @staticmethod
    def _is_local_ip(ip: str) -> bool:
        return ip.startswith("127.") or ip == "::1"

    def _hs_acquire(self, conn, ip: str) -> bool:
        """Reserve a 'handshake in progress' slot for a new connection. False = too many, drop it."""
        net = self.cfg.network
        with self._hs_lock:
            if len(self._hs_conns) >= net.max_pending_handshakes:
                return False
            if not self._is_local_ip(ip) and self._hs_by_ip.get(ip, 0) >= net.max_pending_per_ip:
                return False
            self._hs_conns[id(conn)] = ip
            self._hs_by_ip[ip] = self._hs_by_ip.get(ip, 0) + 1
        return True

    def _hs_release(self, conn) -> None:
        with self._hs_lock:
            ip = self._hs_conns.pop(id(conn), None)
            if ip is not None:
                left = self._hs_by_ip.get(ip, 0) - 1
                if left > 0:
                    self._hs_by_ip[ip] = left
                else:
                    self._hs_by_ip.pop(ip, None)

    def _alert_once(self, key: str, message: str, interval: float = 15.0) -> None:
        """security_alert, but at most once per ``interval`` seconds per ``key`` (a stranger must not be
        able to flood the screen with alerts by opening connections)."""
        now = time.monotonic()
        with self._alert_lock:
            if now - self._alert_last.get(key, -1e9) < interval:
                return
            self._alert_last[key] = now
            if len(self._alert_last) > 256:
                self._alert_last = {k: t for k, t in self._alert_last.items() if now - t < interval}
        self.bridge.security_alert.emit(message)
