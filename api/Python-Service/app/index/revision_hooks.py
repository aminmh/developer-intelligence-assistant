"""What optional modules do when a revision becomes ready or a deployment changes.

The core announces both events and imports no module to do it: ``main.py`` registers each module's hook. Hooks run
one after another in the order they were registered, and a hook that raises is logged and skipped, because a
module's problem must never fail indexing or a deployment report.
"""
from __future__ import annotations

import logging
from typing import Any, Callable

logger = logging.getLogger(__name__)

_ready: dict[str, Callable[[str, str], Any]] = {}
_deployed: dict[str, Callable[[str], Any]] = {}


def on_ready(module: str, hook: Callable[[str, str], Any]) -> None:
    """Call ``hook(project_id, source_ref)`` after a revision finishes indexing."""
    _ready[module] = hook


def on_deployed(module: str, hook: Callable[[str], Any]) -> None:
    """Call ``hook(project_id)`` when the commits a project runs have changed."""
    _deployed[module] = hook


def announce_ready(project_id: str, source_ref: str) -> None:
    _run("ready", _ready, project_id, source_ref)


def announce_deployed(project_id: str) -> None:
    _run("deployed", _deployed, project_id)


def _run(event: str, hooks: dict[str, Callable[..., Any]], project_id: str, *args: str) -> None:
    for module, hook in list(hooks.items()):
        try:
            hook(project_id, *args)
        except Exception:  # noqa: BLE001 — see the module docstring
            logger.warning("revision_hook_failed event=%s module=%s project=%s", event, module, project_id, exc_info=True)
