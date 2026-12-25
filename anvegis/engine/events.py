"""The event sink the engine reports to.

The engine is UI-agnostic: it only calls ``sink.<event>.emit(...)``. In the app the sink is
:class:`anvegis.gui.bridge.Bridge` (Qt signals, delivered to the GUI thread automatically); in
tests it can be any object providing the same attributes.
"""

from __future__ import annotations

import threading
from typing import Any, Protocol


class _Emitter(Protocol):
    def emit(self, *args: Any) -> None: ...


class EngineEvents(Protocol):
    buddy_updated: _Emitter  # ()                              presence / status changed
    chat_opened: _Emitter  # (name)                          a live link came up
    chat_closed: _Emitter  # (name)                          a live link went down
    chat_message: _Emitter  # (name, text)                    new 1:1 message (or file)
    group_message: _Emitter  # (group_id, sender, text)
    group_invited: _Emitter  # (group_id, group_name, members, inviter)
    group_render_needed: _Emitter  # (group_id)
    render_needed: _Emitter  # (name)
    receipt_updated: _Emitter  # (conversation_key)
    typing: _Emitter  # (name, group_id, is_typing)
    profile_updated: _Emitter  # (name)
    file_incoming: _Emitter  # (name, filename, size)
    file_offer: _Emitter  # (request_id, name, filename, size, group_id)  a file wants to be accepted: answer with Engine.answer_file_offer
    file_progress: _Emitter  # (name, direction, done, total, speed)
    file_chunks: _Emitter  # (name, direction, filename, verified, total, retries)
    file_done: _Emitter  # (name, direction, path_or_filename)
    file_integrity: _Emitter  # (name, ok, filename)
    file_failed: _Emitter  # (name, direction, filename, reason)
    error: _Emitter  # (message)
    security_alert: _Emitter  # (message)
    key_changed: _Emitter  # (name, old_fingerprint, new_fingerprint) a contact presented a different identity key


class _GuardedEmitter:
    __slots__ = ("_emitter", "_stopped")

    def __init__(self, emitter: _Emitter, stopped: threading.Event):
        self._emitter, self._stopped = emitter, stopped

    def emit(self, *args: Any) -> None:
        if not self._stopped.is_set():
            self._emitter.emit(*args)


class ShutdownGuard:
    """Wraps an event sink so that nothing is emitted once the engine has been shut down.

    Engine worker threads can still be unwinding (closing sockets, reporting a link as closed)
    while the application is quitting. Emitting a Qt signal from such a thread after the GUI
    objects were destroyed can crash the process, so after ``shutdown()`` events are dropped.
    """

    def __init__(self, sink: EngineEvents, stopped: threading.Event):
        self._sink = sink
        self._stopped = stopped
        self._cache: dict = {}

    def __getattr__(self, name: str) -> _GuardedEmitter:
        if name.startswith("_"):
            raise AttributeError(name)
        guarded = self._cache.get(name)
        if guarded is None:
            guarded = self._cache[name] = _GuardedEmitter(getattr(self._sink, name), self._stopped)
        return guarded
