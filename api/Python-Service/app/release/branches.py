"""A branch name as release gate input (@.archcore/release/release-gate-branch-input.spec.md, clauses 1-2, 6).

The gate judges commits only. A branch named for the candidate or the baseline resolves, on every read, to the
newest ready commit revision recorded on that branch: the latest ``commit.committed_at`` (compared in UTC), then
the latest registration. Working trees and uploads never resolve from a branch.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

_OLDEST = datetime.min.replace(tzinfo=timezone.utc)


class BranchUnknown(LookupError):
    """No ready commit revision is recorded on the branch."""


def validate_branch_name(branch: object) -> str:
    """The Git source's own branch validation, so the gate accepts exactly the names a source can sync."""
    from telemetry.git_source import validate_branch

    if not isinstance(branch, str) or len(branch) > 255:
        raise ValueError("Enter a valid Git branch name.")
    return validate_branch(branch)


def _committed(row: dict[str, Any]) -> datetime:
    value = (row.get("commit") or {}).get("committed_at")
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return _OLDEST
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def newest_on_branch(registry: Any, project_id: str, branch: str, *, required: bool = True) -> dict[str, Any] | None:
    """``branch``, the resolved ``commit_sha``, its ``revision_id`` and ``committed_at``; None when ``required`` is
    false and nothing is recorded, else ``BranchUnknown``."""
    branch = validate_branch_name(branch)
    rows = [row for row in registry.project_revisions(project_id)
            if row.get("state") == "ready" and row.get("source_kind", "git") == "git" and row.get("revision_id")
            and (row.get("commit") or {}).get("branch") == branch]
    if not rows:
        if required:
            raise BranchUnknown(f"No indexed commit is recorded on branch {branch}.")
        return None
    newest = max(rows, key=lambda row: (_committed(row), str(row.get("created_at") or "")))
    return {"branch": branch, "commit_sha": newest["commit_sha"], "revision_id": newest["revision_id"],
            "committed_at": (newest.get("commit") or {}).get("committed_at")}


def indexed_branches(registry: Any, project_id: str) -> list[dict[str, Any]]:
    """Clause 9's indexed half: each branch with a ready commit revision, at its newest commit, by name."""
    newest: dict[str, dict[str, Any]] = {}
    for row in registry.project_revisions(project_id):
        branch = (row.get("commit") or {}).get("branch")
        if row.get("state") != "ready" or row.get("source_kind", "git") != "git" or not isinstance(branch, str) or not branch:
            continue
        current = newest.get(branch)
        if current is None or (_committed(row), str(row.get("created_at") or "")) > (_committed(current), str(current.get("created_at") or "")):
            newest[branch] = row
    return [{"name": name, "indexed_commit": row["commit_sha"], "committed_at": (row.get("commit") or {}).get("committed_at")}
            for name, row in sorted(newest.items())]
