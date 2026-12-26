"""Starts the project handoff."""
from __future__ import annotations


def start(host) -> None:
    from handoff.http import router

    host.app.include_router(router)


def keep_data() -> None:
    from telemetry.retention import keep_revisions

    keep_revisions("handoff", "Held for a project handoff.", _held_revisions)


def _held_revisions(project_id: str) -> set[str]:
    from handoff.holds import held_revisions

    return held_revisions(project_id)
