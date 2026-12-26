"""How each Jira task turned out, from its status history (.archcore/planning/developer-measures.spec.md clauses 5-7).

One result per task: failed when it was rejected, reopened after done, or sent back from review or test; else succeeded
once it is done. It goes to the assignee at that moment.
"""
from __future__ import annotations

import json
from typing import Any

REJECTED, REOPENED, SENT_BACK = "rejected", "reopened", "sent back"


def outcome_of(row: dict[str, Any], *, done: set[str], review: set[str], rejected: set[str], names: dict[str, str], since: str) -> dict[str, Any] | None:
    """``names``: Jira user key -> name. Only what happened after ``since`` counts; None when nothing did."""
    if row["type"].lower() == "epic":
        return None
    changes = sorted(json.loads(row["history_json"]), key=lambda change: change[0])
    handovers = [change for change in changes if change[1] == "assignee"]
    person = names.get(handovers[0][2] or "") if handovers else row["assignee"]
    failure = finish = None
    for at, field, before, after in changes:
        if field == "assignee":
            person = names.get(after or "")
            continue
        why = (REJECTED if after in rejected and before not in rejected else REOPENED if before in done and after not in done | rejected
               else SENT_BACK if before in review and after not in done | rejected | review else None)
        if why and at >= since and failure is None:
            failure = {"reason": why, "at": at, "person": person}
        if after in done and before not in done:
            finish = {"at": at, "person": person}
    is_done = row["status_id"] in done
    if is_done and finish is None and row["resolved_at"]:  # created as done, or its history was cut
        finish = {"at": row["resolved_at"], "person": row["assignee"]}
    finish = finish if is_done and finish and finish["at"] >= since else None
    if failure is None and finish is None:
        return None
    result = failure or finish
    return {"key": row["issue_key"], "title": row["title"], "points": row["points"], "result": "failed" if failure else "succeeded", "reason": failure["reason"] if failure else None,
            "at": result["at"], "person": result["person"], "finished": finish, "finished_later": bool(failure and finish and finish["at"] > failure["at"])}


def outcomes(issues: list[dict[str, Any]], statuses: dict[str, dict[str, str]], settings: dict[str, Any], names: dict[str, str], since: str) -> list[dict[str, Any]]:
    """Newest first."""
    review, rejected = set(settings["review"]), set(settings["rejected"])
    done = {identity for identity, status in statuses.items() if status.get("category") == "done"} - rejected
    found = (outcome_of(row, done=done, review=review - done - rejected, rejected=rejected, names=names, since=since) for row in issues)
    return sorted((row for row in found if row), key=lambda row: (row["at"], row["key"]), reverse=True)
