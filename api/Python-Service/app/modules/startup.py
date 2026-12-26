"""Starts each enabled module from its entry file, the ``entry`` of ``config/modules.yml``.

An entry file imports its module only inside its functions, so a module that is off loads no route. It has:

- ``start(host)``: only when the module is on. Adds its routes, agent tools, revision hooks, startup and timed work.
  It imports everything first, so a module that cannot be loaded has added nothing.
- ``keep_data()``, where a module needs it: always. What it stored goes with its revision, the revisions it needs
  stay, and its interrupted runs are closed, also while the module is off.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from importlib import import_module
import logging
from typing import Any, Callable

from fastapi import FastAPI

from modules import registry

logger = logging.getLogger(__name__)


@dataclass
class _TimedWork:
    label: str
    seconds: float
    work: Callable[[], float | None]
    retry_seconds: float
    show_error: bool
    next_run: float = 0.0


@dataclass
class ModuleHost:
    """What a module may add to the running API besides the core's own registration functions."""

    app: FastAPI
    health_checks: dict[str, Callable[[], str | None]] = field(default_factory=dict)
    setting_checks: dict[str, Callable[[], str | None]] = field(default_factory=dict)
    _startup: list[tuple[str, Callable[[], Any], bool]] = field(default_factory=list)
    _timed: list[_TimedWork] = field(default_factory=list)

    def on_startup(self, label: str, work: Callable[[], Any], *, show_error: bool = False) -> None:
        """Run once, before the API answers and before interrupted runs are closed.

        The log names only the type of an error, because its text can hold addresses and secrets, unless
        ``show_error`` is set.
        """
        self._startup.append((label, work, show_error))

    def every(self, seconds: float, label: str, work: Callable[[], float | None], *, retry_seconds: float | None = None,
              show_error: bool = False) -> None:
        """Run in a thread every ``seconds``; ``work`` may return another wait. Work runs one at a time."""
        self._timed.append(_TimedWork(label, seconds, work, retry_seconds or seconds, show_error))

    def check_health(self, module: str, check: Callable[[], str | None]) -> None:
        """For ``GET /modules``: what keeps this module from working, with the container's name, or None."""
        self.health_checks[module] = check

    def check_setting(self, setting: str, check: Callable[[], str | None]) -> None:
        """For ``GET /modules``: why this setting of ``config/modules.yml`` is not usable, or None."""
        self.setting_checks[setting] = check

    def run_startup(self) -> None:
        for label, work, show_error in self._startup:
            try:
                work()
            except Exception as exc:  # noqa: BLE001 — a module's housekeeping never stops the API
                logger.warning("%s failed: %s", label, exc if show_error else type(exc).__name__)

    async def run_due(self, now: float) -> None:
        for item in self._timed:
            if now < item.next_run:
                continue
            try:
                wait = await asyncio.to_thread(item.work)
                item.next_run = now + (item.seconds if wait is None else wait)
            except Exception as exc:  # noqa: BLE001 — one module's work never stops another's
                logger.warning("%s failed: %s", item.label, exc if item.show_error else type(exc).__name__)
                item.next_run = now + item.retry_seconds


def start_modules(app: FastAPI) -> ModuleHost:
    """Start the enabled modules in manifest order. One that cannot be loaded is reported, and the rest start."""
    host, enabled = ModuleHost(app), registry.enabled()
    for name, spec in registry.manifest().items():
        if name == registry.CORE:
            continue
        entry = import_module(spec["entry"])
        # Not guarded: without it, cleanup could remove a revision this module still needs.
        if hasattr(entry, "keep_data"):
            entry.keep_data()
        if name not in enabled:
            continue
        try:
            entry.start(host)
        except Exception:  # noqa: BLE001 — reported as degraded
            registry.mark_failed_to_load(name)
            logger.exception("Module %s could not be loaded; the others start without it", name)
    return host
