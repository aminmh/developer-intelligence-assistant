"""The readers a decision may pick: parsers that list an application's routes, or its screens and requests."""

from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=1)
def route_readers() -> tuple[str, ...]:
    """Framework plugins that list routes."""
    from agent.core.capability import Capability
    from agent.core.registry import PluginRegistry
    from agent.plugins import register_builtins

    registry = PluginRegistry()
    register_builtins(registry)
    return tuple(sorted(name for name, plugin in registry.frameworks.items()
                        if Capability.ROUTE_ANALYSIS in tuple(getattr(plugin, "capabilities", ()))))


@lru_cache(maxsize=1)
def request_readers() -> tuple[str, ...]:
    """Front ends the UI map can read."""
    from projects.ui_source.ui_map import READERS

    return tuple(sorted(READERS))
