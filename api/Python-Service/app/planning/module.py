"""Starts Planning. Its interrupted runs are closed by the shared run store at every start (spec F6)."""
from __future__ import annotations


def start(host) -> None:
    from planning.http import router
    from planning.team_http import router as team_router
    from planning.jira.http import router as jira_router, sync_due
    from planning.merge_http import editor_router, event_router, poll_due, router as merge_router

    host.app.include_router(router)
    host.app.include_router(jira_router)
    host.app.include_router(team_router)
    host.app.include_router(merge_router)
    host.app.include_router(event_router)
    host.app.include_router(editor_router)
    # The API reads Jira itself, so it works when nobody is signed in.
    host.every(60, "Jira sync round", sync_due)
    host.every(60, "Merge request round", poll_due)
