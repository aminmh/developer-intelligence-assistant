"""Live delivery of contract change events to consumer projects' listeners (IDE extensions).

Spec: @.archcore/frontend-assist/contract-change-notifications.spec.md (delivery).

Modelled on @api/Python-Service/app/telemetry/events.py: an in-process publish/subscribe that is
safe to publish into from any thread. Unlike runtime invalidations, each change event carries data
and is sent to the streams of the consumer projects it concerns only; nothing is coalesced.
A listener that misses events (disconnected, or the process restarted) catches up with the
polling route, using the last ``id`` it saw.
"""

from __future__ import annotations

import asyncio
import json
import threading
from typing import Any, AsyncIterator, Iterable, NamedTuple

KEEPALIVE_SECONDS = 25.0
QUEUE_LIMIT = 100
HEADLINE_ITEMS = 5

_lock = threading.Lock()


class _Subscriber(NamedTuple):
    """One open stream: its loop, its queue, the projects it listens for, and whether it knows events can change."""

    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue
    projects: frozenset[str]
    updates: bool


_subscribers: set[_Subscriber] = set()


def headline(event: dict[str, Any], recipient_project_id: str, recipient_role: str | None = None) -> dict[str, Any]:
    """The compact form pushed to listeners: no full item list, the most severe items first.

    ``recipient_project_id`` is the project the listener watches. ``consumer_project_id`` keeps its old meaning
    for contract, code and draft events (the recipient) and names the consumer that moved for usage events.
    The origin's email stays out of pushes; event detail carries it.
    """
    items = [item for item in event.get("items") or [] if item["severity"] != "safe"][:HEADLINE_ITEMS]
    origin = {key: value for key, value in (event.get("origin") or {}).items() if key != "author_email"} or None
    return {**{key: value for key, value in event.items() if key not in ("items", "origin")},
            "consumer_project_id": event.get("consumer_project_id") or recipient_project_id,
            "recipient_project_id": recipient_project_id,
            "recipient_role": recipient_role or ("provider" if event.get("kind") == "usage" else "consumer"),
            "origin": origin, "headline": items}


def _offer(queue: asyncio.Queue, message: str) -> None:
    try:
        queue.put_nowait(message)
    except asyncio.QueueFull:  # a stalled listener: drop; it backfills through polling
        pass


def publish_change(event: dict[str, Any], consumer_project_ids: Iterable[str],
                   roles: dict[str, str] | None = None, *, updates_only: bool = False) -> int:
    """Send ``event`` to every stream listening for one of ``consumer_project_ids``. Returns streams reached.

    ``roles`` says, per project, whether it receives the event as the contract's ``provider`` or a ``consumer``.
    ``updates_only`` leaves out clients that do not know an event can change after they got it.
    """
    roles = roles or {}
    projects = set(consumer_project_ids)
    if not projects:
        return 0
    with _lock:
        subscribers = tuple(_subscribers)
    reached = 0
    for loop, queue, wanted, updates in subscribers:
        for project_id in sorted(projects & wanted) if updates or not updates_only else ():
            message = f"id: {event['seq']}\nevent: contract.changed\ndata: " \
                      f"{json.dumps(headline(event, project_id, roles.get(project_id)), separators=(',', ':'))}\n\n"
            try:
                loop.call_soon_threadsafe(_offer, queue, message)
                reached += 1
            except RuntimeError:  # the stream's loop has closed
                pass
    return reached


async def change_events(project_ids: Iterable[str], keepalive: float = KEEPALIVE_SECONDS,
                        updates: bool = False) -> AsyncIterator[str]:
    """Server-sent events for the given consumer projects until the client disconnects."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_LIMIT)
    subscriber = _Subscriber(loop, queue, frozenset(project_ids), updates)
    with _lock:
        _subscribers.add(subscriber)
    try:
        yield f"event: connected\ndata: {json.dumps({'projects': sorted(subscriber.projects)})}\n\n"
        while True:
            try:
                yield await asyncio.wait_for(queue.get(), timeout=keepalive)
            except asyncio.TimeoutError:
                yield ": keep-alive\n\n"
    finally:
        with _lock:
            _subscribers.discard(subscriber)


class ChangeWaiter:
    """Long-polling for clients behind proxies that hold back streamed responses.

    Subscribe *before* reading the event list, so an event published between the read and the wait
    is not missed; then ``wait`` returns as soon as one arrives for these projects, or at the timeout.
    """

    def __init__(self, project_ids: Iterable[str], updates: bool = False) -> None:
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_LIMIT)
        self._subscriber = _Subscriber(asyncio.get_running_loop(), self._queue, frozenset(project_ids), updates)

    def __enter__(self) -> "ChangeWaiter":
        with _lock:
            _subscribers.add(self._subscriber)
        return self

    def __exit__(self, *_exc: object) -> None:
        with _lock:
            _subscribers.discard(self._subscriber)

    async def wait(self, timeout: float) -> bool:
        try:
            await asyncio.wait_for(self._queue.get(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False


def subscriber_count() -> int:
    with _lock:
        return len(_subscribers)
