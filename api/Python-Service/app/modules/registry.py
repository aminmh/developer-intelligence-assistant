"""Which modules this install runs: ``config/modules.yml`` narrowed by ``DIA_MODULES``.

Spec: .archcore/modules/optional-modules.spec.md. ``DIA_MODULES`` lists modules and bundles, separated by commas;
unset or empty runs every module. The core always runs.
"""
from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path

import yaml

MANIFEST = Path(__file__).resolve().parents[1] / "config" / "modules.yml"
CORE = "core"
# Modules that no longer exist, and what a selection that still names one runs instead, so an upgrade starts.
RETIRED = {"release-gate": "regression"}


class ModuleSelectionError(ValueError):
    """The selection or the manifest cannot be started; the message names the module at fault."""


@lru_cache(maxsize=1)
def manifest() -> dict[str, dict]:
    """Every module in manifest order. Read-only: callers share it."""
    return yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))["modules"]


def bundles(modules: dict[str, dict]) -> dict[str, list[str]]:
    """Named groups for ``DIA_MODULES``: the modules of one audience, or every module."""
    optional = [name for name in modules if name != CORE]
    return {**{audience: [name for name in optional if modules[name]["audience"] in (audience, "both")
                          and modules[name].get("bundled", True)] for audience in ("developer", "team")},
            "all": optional}


def developer_only(selection: str) -> bool:
    """A developer's own install: ``developer`` is selected, and neither ``team`` nor ``all``."""
    listed = {item.strip() for item in selection.split(",")}
    return "developer" in listed and not listed & {"team", "all"}


def resolve(selection: str, modules: dict[str, dict]) -> tuple[str, ...]:
    """The modules to run, in manifest order: the core, the selected ones and every module they require.

    What a module only ``uses`` is not added: the link is off until someone selects that module.
    """
    _refuse_broken_requires(modules)
    groups = bundles(modules)
    listed = [RETIRED.get(name, name) for item in selection.split(",") if (name := item.strip())]
    if unknown := [name for name in listed if name not in modules and name not in groups]:
        raise ModuleSelectionError(
            f"DIA_MODULES names no module or bundle: {', '.join(unknown)}. "
            f"Choose from {', '.join([*groups, *(name for name in modules if name != CORE)])}.")
    pending = [CORE, *(module for name in listed or ["all"] for module in groups.get(name, [name]))]
    chosen: set[str] = set()
    while pending:
        name = pending.pop()
        if name not in chosen:
            chosen.add(name)
            pending.extend(modules[name]["requires"])
    return tuple(name for name in modules if name in chosen)


def enabled() -> tuple[str, ...]:
    """The modules this install runs, in manifest order."""
    return _resolved(os.getenv("DIA_MODULES", ""))


def is_enabled(name: str) -> bool:
    return name in enabled()


_failed_to_load: set[str] = set()


def mark_failed_to_load(name: str) -> None:
    """This module is on, but the API runs without it (modules/startup.py)."""
    _failed_to_load.add(name)


def failed_to_load(name: str) -> bool:
    return name in _failed_to_load


class ModuleOff(RuntimeError):
    """A module this one only ``uses`` does not run here; the message names it and can be shown."""


def why_off(name: str) -> str | None:
    """Why nothing may be read from this module, for the reader's "not available, because"; None while it runs."""
    if is_enabled(name) and not failed_to_load(name):
        return None
    title = manifest()[name]["title"]
    return f"The module {title} " + ("could not be loaded." if is_enabled(name) else "is switched off.")


def require_on(name: str) -> None:
    """For a reader that already reports any failure of its source: raise ``ModuleOff`` unless the module runs."""
    if reason := why_off(name):
        raise ModuleOff(reason)


@lru_cache(maxsize=8)
def _resolved(selection: str) -> tuple[str, ...]:
    return resolve(selection, manifest())


def _refuse_broken_requires(modules: dict[str, dict]) -> None:
    """Follow ``requires`` from each module; a name that is on its own path closes a cycle."""
    checked: set[str] = set()

    def follow(name: str, path: list[str]) -> None:
        if name in path:
            raise ModuleSelectionError(f"Modules require each other in a cycle: {' -> '.join([*path[path.index(name):], name])}.")
        if name in checked:
            return
        for required in modules[name]["requires"]:
            if required not in modules:
                raise ModuleSelectionError(f"Module {name} requires {required}, which config/modules.yml does not list.")
            follow(required, [*path, name])
        checked.add(name)

    for name in modules:
        follow(name, [])
