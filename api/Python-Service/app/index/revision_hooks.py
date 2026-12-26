"""What optional modules do when a revision is stored or becomes ready, or a deployment changes.

The core announces these events and imports no module to do it: each module's entry file registers its hook. Hooks run
one after another in the order they were registered, and a hook that raises is logged and skipped, because a
module's problem must never fail indexing or a deployment report.
"""
from __future__ import annotations

import logging
from typing import Any, Callable

logger = logging.getLogger(__name__)

_stored: dict[str, Callable[[str, str], Any]] = {}
_ready: dict[str, Callable[[str, str], Any]] = {}
_deployed: dict[str, Callable[[str], Any]] = {}
_deployments_changed: dict[str, Callable[[], Any]] = {}


def on_stored(module: str, hook: Callable[[str, str], Any]) -> None:
    """Call ``hook(project_id, source_ref)`` once a commit's archive is stored and its indexing is queued.

    The request that uploaded the archive waits for the hook, and announces the same revision again when it is
    uploaded again before it is ready.
    """
    _stored[module] = hook


def on_ready(module: str, hook: Callable[[str, str], Any]) -> None:
    """Call ``hook(project_id, source_ref)`` after a revision finishes indexing."""
    _ready[module] = hook


def on_deployed(module: str, hook: Callable[[str], Any]) -> None:
    """Call ``hook(project_id)`` when the commits a project runs have changed."""
    _deployed[module] = hook


def on_deployments_changed(module: str, hook: Callable[[], Any]) -> None:
    """Call ``hook()`` once for a report that changed anything, also when it lists no container any more."""
    _deployments_changed[module] = hook


def announce_stored(project_id: str, source_ref: str) -> None:
    _run("stored", _stored, project_id, source_ref)


def announce_ready(project_id: str, source_ref: str) -> None:
    _run("ready", _ready, project_id, source_ref)


def announce_deployed(project_id: str) -> None:
    _run("deployed", _deployed, project_id)


def announce_deployments_changed() -> None:
    _run("deployments_changed", _deployments_changed)


def _run(event: str, hooks: dict[str, Callable[..., Any]], *args: str) -> None:
    for module, hook in list(hooks.items()):
        try:
            hook(*args)
        except Exception:  # noqa: BLE001 — see the module docstring
            logger.warning("revision_hook_failed event=%s module=%s project=%s", event, module, args[0] if args else "-",
                           exc_info=True)
