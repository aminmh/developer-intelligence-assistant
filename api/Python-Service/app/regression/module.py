"""Starts the regression check."""
from __future__ import annotations


def start(host) -> None:
    from agent_tools.builtins import register_tools
    from agent_tools.regression import REGRESSION_TOOLS
    from regression.http import router

    host.app.include_router(router)
    register_tools("regression", REGRESSION_TOOLS)


def keep_data() -> None:
    from runs.store import register_recovery

    register_recovery("regression_check", _checks_interrupted)
    register_recovery("regression_replay", _replays_interrupted)


def _checks_interrupted(runs: list[dict]) -> None:
    from regression.store import on_checks_interrupted

    on_checks_interrupted(runs)


def _replays_interrupted(runs: list[dict]) -> None:
    from regression.store import on_replays_interrupted

    on_replays_interrupted(runs)
