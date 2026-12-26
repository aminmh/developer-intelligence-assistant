"""Where a fixed bug may come from (.archcore/planning/developer-measures.spec.md clauses 11-13).

The commits that fixed it changed lines that earlier commits wrote. Those are suggestions: the commit that last changed a
line is often not the cause. A bug counts for a person only after an admin confirmed one of them.
"""
from __future__ import annotations

from collections import Counter
import json
from typing import Any

from developer_measures.store import MeasuresStore
from planning.store import now_iso

MAX_CANDIDATES = 5
CONFIRMED, REJECTED = "confirmed", "rejected"


def bugs(store: MeasuresStore, project_id: str, results: list[dict[str, Any]], types: dict[str, str], bug_types: set[str]) -> list[dict[str, Any]]:
    """Every fixed bug with its likely sources and what an admin decided. ``types``: Jira key -> issue type."""
    commits = store.rows("measure_commits", project_id, "at DESC")
    known = {(row["repository"], row["sha"]): row for row in commits}
    fixes: dict[str, list[dict[str, Any]]] = {}
    for row in commits:
        for key in json.loads(row["keys_json"]):
            fixes.setdefault(key, []).append(row)
    decided = {row["issue_key"]: row for row in store.rows("measure_bugs", project_id)}
    found = []
    for result in results:
        key = result["key"]
        if types.get(key) not in bug_types or not result["finished"]:
            continue
        repairs = fixes.get(key, [])
        own, lines = {(row["repository"], row["sha"]) for row in repairs}, Counter()
        for row in repairs:
            for sha, count in json.loads(row["origins_json"]).items():
                if (row["repository"], sha) not in own:
                    lines[(row["repository"], sha)] += count
        candidates = [{"repository": repository, "sha": sha, "lines": count, **({name: known[(repository, sha)][name] for name in ("person_id", "subject", "at")} if (repository, sha) in known
                       else {"person_id": None, "subject": None, "at": None})} for (repository, sha), count in lines.most_common(MAX_CANDIDATES)]
        choice = decided.get(key)
        found.append({"issue_key": key, "title": result["title"], "fixed_at": result["finished"]["at"], "fixes": [{"repository": row["repository"], "sha": row["sha"], "subject": row["subject"]} for row in repairs],
                      "candidates": candidates, "decision": {name: choice[name] for name in ("state", "repository", "sha", "person_id", "reason", "decided_by", "decided_at")} if choice else None})
    return found


def decide(store: MeasuresStore, project_id: str, issue_key: str, *, confirm: bool, repository: str, sha: str, reason: str, actor: str) -> None:
    """Confirm the source commit, or say that no commit of the team caused the bug."""
    commit = None
    if confirm:
        commit = next((row for row in store.rows("measure_commits", project_id) if row["repository"] == repository and row["sha"] == sha), None)
        if commit is None or not commit["person_id"]:
            raise ValueError("DIA has no commit of someone on the team list with this number.")
    with store.connect() as db:
        db.execute("INSERT OR REPLACE INTO measure_bugs(project_id, issue_key, state, repository, sha, person_id, reason, decided_by, decided_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (project_id, issue_key, CONFIRMED if confirm else REJECTED, commit and commit["repository"], commit and commit["sha"], commit and commit["person_id"], reason, actor, now_iso()))
