"""A small pool of daemon worker threads for short background jobs (flushing an outbox, sending a group update).

Before, every such job got a thread of its own, so a message to a 1,000-member group started 1,000 threads at
once.  Workers are started on demand (up to ``workers``), jobs that carry a ``key`` are de-duplicated while they
are still waiting (two requests to flush the same contact's outbox are one job - the job reads the current
state when it runs), and the threads are daemons, so a job stuck on a dead peer never delays exit."""

from __future__ import annotations

import collections
import logging
import threading

log = logging.getLogger(__name__)


class BackgroundPool:
    def __init__(self, workers: int, stop: threading.Event, name: str = "anv-bg"):
        self._max = max(1, workers)
        self._stop = stop
        self._name = name
        self._cv = threading.Condition()
        self._queue: collections.deque = collections.deque()
        self._waiting: set = set()  # keys of jobs that are queued but not started
        self._threads = 0
        self._idle = 0

    def submit(self, fn, *args, key=None) -> bool:
        """Queue ``fn(*args)``.  Returns False if an identical keyed job is already waiting (nothing queued)."""
        if self._stop.is_set():
            return False
        with self._cv:
            if key is not None:
                if key in self._waiting:
                    return False
                self._waiting.add(key)
            self._queue.append((key, fn, args))
            if self._idle == 0 and self._threads < self._max:
                self._threads += 1
                threading.Thread(target=self._run, daemon=True, name=f"{self._name}-{self._threads}").start()
            else:
                self._cv.notify()
        return True

    def pending(self) -> int:
        with self._cv:
            return len(self._queue)

    def _run(self) -> None:
        while True:
            with self._cv:
                while not self._queue:
                    if self._stop.is_set():
                        self._threads -= 1
                        return
                    self._idle += 1
                    self._cv.wait(2.0)
                    self._idle -= 1
                key, fn, args = self._queue.popleft()
                if key is not None:
                    self._waiting.discard(key)  # a new request from now on is a new job
            if self._stop.is_set():
                continue
            try:
                fn(*args)
            except Exception:  # noqa: BLE001 - one failing job must not kill the worker
                log.exception("background job failed")
