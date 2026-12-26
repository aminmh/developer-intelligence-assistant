"""Starts the release gate."""
from __future__ import annotations


def start(host) -> None:
    from index import revision_hooks
    from release.auto import record_deployed_quietly, start_checks_quietly
    from release.http import router

    host.app.include_router(router)
    # The manifest lists the API contracts first, so a check reads the contracts of the revision that became ready.
    revision_hooks.on_ready("release-gate", start_checks_quietly)
    revision_hooks.on_deployed("release-gate", record_deployed_quietly)


def keep_data() -> None:
    from telemetry.retention import keep_revisions

    keep_revisions("release-gate", "Recorded release baseline of an environment.", _recorded_revisions)


def _recorded_revisions(project_id: str) -> set[str]:
    from release.baseline import recorded_revisions

    return recorded_revisions(project_id)
