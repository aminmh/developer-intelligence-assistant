"""Starts the test bootstrapper and the checks for agent-written tests."""
from __future__ import annotations


def start(host) -> None:
    from agent_tools.builtins import register_tools
    from agent_tools.testing import TESTING_TOOLS
    from bootstrap.http import router as bootstrap_router
    from testguard.http import router as testguard_router

    host.app.include_router(bootstrap_router)
    host.app.include_router(testguard_router)
    register_tools("test-checks", TESTING_TOOLS)
