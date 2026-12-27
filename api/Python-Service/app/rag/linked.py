"""Which linked projects one answer may read. Spec: @.archcore/linked-repositories/linked-repositories.spec.md

The web server names the projects its user can read. Here only real partners stay, only those whose source may go to the
external model, and each gets one revision for the whole answer.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)
MAX_LINKED = 5
RESOLVED = "resolved_linked_projects"
LEFT_OUT = "resolved_linked_left_out"


def with_linked_projects(body: dict[str, Any], *, trusted: bool) -> dict[str, Any]:
    """The body without the client's word on linked projects. ``trusted``: the request carries the internal secret."""
    asked, version = body.get("linked_projects"), body.get("linked_version")
    body = {key: value for key, value in body.items() if key not in ("linked_projects", "linked_version", RESOLVED, LEFT_OUT)}
    project_id = body.get("project_id")
    if not trusted or not isinstance(asked, list) or not asked or not isinstance(project_id, str) or not project_id or body.get("use_remote", True) is not True:
        return body
    try:
        allowed, left_out = _resolved(project_id, {name for name in asked if isinstance(name, str)}, live=version == "live")
    except Exception as exc:  # noqa: BLE001 — the answer still covers its own project
        logger.warning("linked_projects_unavailable error_type=%s", type(exc).__name__)
        return body
    return {**body, RESOLVED: allowed, LEFT_OUT: left_out}


def _resolved(project_id: str, asked: set[str], *, live: bool) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    from infra.remote_consent import remote_source_allowed
    from modules.registry import why_off

    if why_off("frontend"):
        return [], []
    from projects.frontend.linked import linked_projects
    from projects.linked_versions import versions

    roles: dict[str, list[str]] = {}
    for row in linked_projects(project_id):
        if row["project_id"] in asked and row["project_id"] != project_id:
            roles.setdefault(row["project_id"], []).append(row["role"])
    allowed: list[dict[str, Any]] = []
    left_out: list[dict[str, str]] = []
    for name, played in roles.items():
        if not remote_source_allowed(name):
            left_out.append({"project_id": name, "reason": "Its source may not go to the external model."})
            continue
        found = versions(name)
        chosen = (found["live"] if live else None) or found["newest"]
        if not chosen:
            left_out.append({"project_id": name, "reason": "It has no indexed revision yet."})
        elif len(allowed) == MAX_LINKED:
            left_out.append({"project_id": name, "reason": f"An answer reads at most {MAX_LINKED} linked projects."})
        else:
            is_live = live and bool(found["live"])
            allowed.append({"project_id": name, "roles": played, "revision_id": chosen["revision_id"], "commit_sha": chosen["commit_sha"],
                            "version": "live" if is_live else "newest",
                            **({"note": f"Its live version is unknown, so the newest is read. {found['live_unknown']}"} if live and not is_live else {})})
    return allowed, left_out
