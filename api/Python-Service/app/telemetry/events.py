"""In-process invalidation events for active Runtime views.

Each event makes every open Runtime view refetch, and a refetch rebuilds the revision summary in
ClickHouse. Ingest publishes often (one profile upload per sampled request, host-agent reports), so
each stream sends at most one event per MIN_INTERVAL_SECONDS: changes inside the interval are
coalesced into one event sent when it ends, and the last change is never dropped.

``runtime.alert`` says that performance alerts were stored. Open pages then ask for the ones they may see.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import AsyncIterator

MIN_INTERVAL_SECONDS = 5.0
KEEPALIVE_SECONDS = 15.0
UPDATED, ALERT = "runtime.updated", "runtime.alert"

_lock = threading.Lock()
# Each open stream's wake-up event per kind and the loop it belongs to; publish may run in a worker thread.
_subscribers: set["_Stream"] = set()


class _Stream:
    """What one open stream still has to send. Touched only from its own loop."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop, self.changed, self.pending = loop, asyncio.Event(), set()

    def add(self, kind: str) -> None:
        self.pending.add(kind)
        self.changed.set()


def _publish(kind: str) -> None:
    with _lock:
        subscribers = tuple(_subscribers)
    for stream in subscribers:
        try:
            stream.loop.call_soon_threadsafe(stream.add, kind)
        except RuntimeError:  # the stream's loop has closed
            pass


def _message(kind: str) -> str:
    return f"event: {kind}\ndata: {json.dumps({'type': kind}, separators=(',', ':'))}\n\n"


def publish_runtime_update() -> None:
    """Notify listeners that aggregates changed; payload contains no project data. Safe from any thread."""
    _publish(UPDATED)


def publish_runtime_alert() -> None:
    """Notify listeners that alerts were stored; payload contains no project data. Safe from any thread."""
    _publish(ALERT)


async def runtime_events(min_interval: float = MIN_INTERVAL_SECONDS) -> AsyncIterator[str]:
    stream = _Stream(asyncio.get_running_loop())
    with _lock:
        _subscribers.add(stream)
    last_sent = float("-inf")
    try:
        yield "event: connected\ndata: {}\n\n"
        while True:
            # An update inside the interval waits for its end; an alert does not wait.
            wait = max(0.0, last_sent + min_interval - time.monotonic()) if UPDATED in stream.pending else KEEPALIVE_SECONDS
            if wait > 0 and ALERT not in stream.pending:
                stream.changed.clear()
                try:
                    await asyncio.wait_for(stream.changed.wait(), timeout=wait)
                except asyncio.TimeoutError:
                    if not stream.pending:
                        yield ": keep-alive\n\n"
                continue
            if ALERT in stream.pending:
                stream.pending.discard(ALERT)
                yield _message(ALERT)
                continue
            stream.pending.discard(UPDATED)
            last_sent = time.monotonic()
            yield _message(UPDATED)
    finally:
        with _lock:
            _subscribers.discard(stream)
