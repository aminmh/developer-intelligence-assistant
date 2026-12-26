"""A developer's next task after a merge (.archcore/planning/planning.spec.md clauses 23-29, F5).

The order is decided here, by code: roadmap priority first, then work this merge unblocked, the same epic and the same
component. A suggested task is held for one person for 24 hours. A skip is stored to improve the next suggestion and is
never a measure.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import sqlite3
from typing import Any, Callable

from planning import assignment, candidates, service, team
from planning.jira.client import JiraClient
from planning.store import Conflict, PlanningStore, insert, new_id, now_iso

HOLD = timedelta(hours=24)
SIMILAR_POINTS = 10.0  # tasks this close to the best one count as equally urgent
ALTERNATIVES = 2
SKIPPED_DAYS, KEPT_DAYS = 30, 180


def _ago(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def held_keys(rows: list[dict[str, Any]], person_id: str, now: str) -> set[str]:
    """Tasks held for someone else right now."""
    return {row["issue_key"] for row in rows if row["state"] == "held" and row["held_until"] > now and row["person_id"] != person_id}


def _listed(store: PlanningStore, project_id: str) -> list[dict[str, Any]]:
    """The rows of the newest recommendation in the team's order, or a list made now when there is none yet."""
    found = service.view(store, project_id)
    if found is None:
        return candidates.build(store, project_id, today=service.today())["rows"]
    rejected = {row["id"] for row in found["rejected_rows"]}
    return [row for row in found["rows"] if row["id"] not in rejected]


def _with_moves(rows: list[dict[str, Any]]) -> list[tuple[float, dict[str, Any]]]:
    """The score that places each row: a row that a person moved counts like the row it was put before."""
    placed, below = [], 0.0
    for row in reversed(rows):
        below = below if row.get("moved") else row["score"]
        placed.append((below, row))
    return placed[::-1]


def options(store: PlanningStore, project_id: str, person: dict[str, Any], merged_keys: list[str]) -> list[dict[str, Any]]:
    """The suggested task and its alternatives, best first; empty when nothing fits."""
    situation = assignment.Situation(store, project_id, commits=lambda _project: None)
    merged = {key for row in store.rows("planning_merges", project_id) for key in json.loads(row["issue_keys_json"])} | set(merged_keys)
    mine = [situation.by_key[key] for key in merged_keys if key in situation.by_key]
    now, rows = now_iso(), store.rows("planning_next_tasks", project_id)
    taken = held_keys(rows, person["person_id"], now) | {row["issue_key"] for row in rows if row["person_id"] == person["person_id"] and row["state"] == "skipped"
                                                         and row["decided_at"] > _ago(SKIPPED_DAYS)}
    found = []
    for position, (score, row) in enumerate(_with_moves(_listed(store, project_id))):
        issue = situation.by_key.get(row["jira_key"] or "")
        if not row.get("jira_url") or not issue or issue["category"] != "new" or issue["assignee"] or issue["issue_key"] in taken | set(merged_keys):
            continue
        waits = [other for other in json.loads(issue["blocked_by_json"]) if other["category"] != "done"]
        if any(other["key"] not in merged for other in waits):
            continue
        area, _text = situation.area_rank(person, issue)
        if area == 0:
            continue
        freed = sorted({other["key"] for other in json.loads(issue["blocked_by_json"])} & set(merged_keys))
        epic = bool(issue["epic_key"]) and any(other["epic_key"] == issue["epic_key"] for other in mine)
        areas = team.areas_of_issue(issue)
        near = any(areas & team.areas_of_issue(other) for other in mine)
        reasons = [f"It has {score:g} points on the list{', placed there by a person' if row.get('moved') else ''}."]
        if freed:
            reasons.append(f"Your merge finished {', '.join(freed)}, which it waited for.")
        elif waits:
            reasons.append(f"It waited for {', '.join(other['key'] for other in waits)}, which is merged but still open in Jira.")
        if epic:
            reasons.append(f"It is in the same epic as your merge ({issue['epic_key']}).")
        reasons.append(f"It is in {', '.join(sorted(areas & situation.areas[person['person_id']]))}, where you work." if area == 2 else
                       "Your area is not known yet, so check that it suits you." if areas else "Jira names no component for it, so check that it suits you.")
        if not merged_keys:
            reasons.append("The merge request names no Jira issue, so only the list and your area count.")
        found.append(((area, bool(freed), epic, near), score, position, {
            "issue_key": issue["issue_key"], "title": row["title"], "url": row["jira_url"], "size": row["size"], "due_on": row["due_on"], "reasons": reasons}))
    # A task in the person's own area always comes before one whose area is unknown (clause 24).
    known = [entry for entry in found if entry[0][0] == 2] or found
    best = max((score for _near, score, _position, _task in known), default=0)

    def order(entry: tuple[Any, ...]) -> tuple[Any, ...]:
        closeness, score, position, _task = entry
        similar = score >= best - SIMILAR_POINTS
        return (not similar, *(-int(value) if similar else 0 for value in closeness), -score, position)
    known.sort(key=order)
    return [task for _near, _score, _position, task in known[:1 + ALTERNATIVES]]


def record_merge(store: PlanningStore, repository: dict[str, Any], merge: dict[str, Any], person: dict[str, Any] | None) -> str | None:
    """Store the merge and its suggestion in one step; None when it was handled before (clause 28)."""
    project_id = repository["project_id"]
    tasks = options(store, project_id, person, merge["keys"]) if person and person["availability"] else []
    state, note = ("no_person", "The author is not on the team list.") if person is None else ("suggested", "") if tasks else (
        "no_task", "The author is not available now." if not person["availability"] else "No ready, unassigned task in this area is on the list.")
    merge_id = new_id("pmr")
    try:
        with store.connect() as db:
            if person is None and db.execute("SELECT 1 FROM planning_merges WHERE project_id=? AND author_username=? AND state='dismissed'", (project_id, merge["author_username"])).fetchone():
                state = "dismissed"  # a bot, or someone from another team
            insert(db, "planning_merges", {"merge_id": merge_id, "project_id": project_id, "repository_id": repository["repository_id"], **{key: value for key, value in merge.items() if key != "keys"},
                                           "issue_keys_json": json.dumps(merge["keys"]), "person_id": person["person_id"] if person else None, "state": state, "note": note, "created_at": now_iso()})
            if tasks:
                _hold(db, project_id, person["person_id"], merge_id, tasks)
    except sqlite3.IntegrityError:
        return None
    return state


def _hold(db: sqlite3.Connection, project_id: str, person_id: str, merge_id: str | None, tasks: list[dict[str, Any]]) -> None:
    """Hold the first task nobody else got in the meantime. The person's earlier open suggestion ends."""
    now = datetime.now(timezone.utc)
    rows = [dict(row) for row in db.execute("SELECT * FROM planning_next_tasks WHERE project_id=? AND state='held'", (project_id,))]
    free = [task for task in tasks if task["issue_key"] not in held_keys(rows, person_id, now.isoformat())]
    if not free:
        return
    db.execute("UPDATE planning_next_tasks SET state='replaced', decided_at=? WHERE project_id=? AND person_id=? AND state='held'", (now.isoformat(), project_id, person_id))
    insert(db, "planning_next_tasks", {"next_id": new_id("pnt"), "project_id": project_id, "person_id": person_id, "merge_id": merge_id, "issue_key": free[0]["issue_key"],
                                       "options_json": json.dumps(free), "state": "held", "held_until": (now + HOLD).isoformat(), "created_at": now.isoformat()})


def set_author(store: PlanningStore, project_id: str, merge_id: str, person_id: str | None, *, actor: str) -> None:
    """An operator says who made the merge request, or that nobody on this team did. The next one of this author is then
    handled by itself."""
    if person_id is None:
        merge = store.update("planning_merges", "merge_id", project_id, merge_id, {})
        with store.connect() as db:
            db.execute("UPDATE planning_merges SET state='dismissed', note=? WHERE project_id=? AND author_username=? AND state='no_person'",
                       (f"{actor} said the author is not on this team.", project_id, merge["author_username"]))
        return
    person = next((row for row in team.members(store, project_id) if row["person_id"] == person_id), None)
    merge = next((row for row in store.rows("planning_merges", project_id) if row["merge_id"] == merge_id), None)
    if person is None or merge is None:
        raise KeyError(merge_id)
    if merge["state"] != "no_person":
        raise Conflict("Someone chose the author in the meantime. Reload the page.")
    tasks = options(store, project_id, person, json.loads(merge["issue_keys_json"])) if person["availability"] else []
    with store.connect() as db:
        db.execute("UPDATE planning_people SET git_username=?, updated_by=?, updated_at=? WHERE person_id=?", (merge["author_username"], actor, now_iso(), person_id))
        db.execute("UPDATE planning_merges SET person_id=?, state=?, note=? WHERE merge_id=?",
                   (person_id, "suggested" if tasks else "no_task", "" if tasks else "No ready, unassigned task in this area is on the list.", merge_id))
        if tasks:
            _hold(db, project_id, person_id, merge_id, tasks)


def _open(store: PlanningStore, project_id: str, next_id: str, person_id: str | None = None) -> dict[str, Any]:
    """The open suggestion. Another person's reads like one that does not exist (clause 29)."""
    row = next((row for row in store.rows("planning_next_tasks", project_id) if row["next_id"] == next_id and person_id in (None, row["person_id"])), None)
    if row is None:
        raise KeyError(next_id)
    if row["state"] != "held":
        raise Conflict("This suggestion was answered or replaced already. Reload the page.")
    return row


def accept(store: PlanningStore, project_id: str, next_id: str, person_id: str, issue_key: str, client: Callable[[], JiraClient], *, actor: str) -> str:
    """Assign the suggested task or an alternative to the person it was suggested to."""
    row = _open(store, project_id, next_id, person_id)
    if all(task["issue_key"] != issue_key for task in json.loads(row["options_json"])):
        raise ValueError("This task is not part of the suggestion.")
    # Taken before Jira is asked: two people who accept the same alternative at the same moment must not both get it.
    with store.connect() as db:
        others = [dict(other) for other in db.execute("SELECT * FROM planning_next_tasks WHERE project_id=? AND state='held'", (project_id,))]
        if issue_key in held_keys(others, person_id, now_iso()):
            raise Conflict("This task is held for someone else at the moment. Pick another one.")
        db.execute("UPDATE planning_next_tasks SET issue_key=?, held_until=? WHERE next_id=? AND state='held'", (issue_key, (datetime.now(timezone.utc) + HOLD).isoformat(), next_id))
    result = assignment.assign(store, project_id, client(), [{"issue_key": issue_key, "person_id": person_id}], actor=actor, via="next_task")[0]
    if result["state"] != "assigned":
        raise Conflict(result["note"])
    _close(store, project_id, next_id, "accepted", actor)
    return result["note"]


def skip(store: PlanningStore, project_id: str, next_id: str, person_id: str, reason: str, *, actor: str) -> None:
    _open(store, project_id, next_id, person_id)
    _close(store, project_id, next_id, "skipped", actor, reason)


def withdraw(store: PlanningStore, project_id: str, next_id: str, *, actor: str) -> None:
    _open(store, project_id, next_id)
    _close(store, project_id, next_id, "withdrawn", actor)


def change(store: PlanningStore, project_id: str, next_id: str, issue_key: str, *, actor: str) -> None:
    """An operator picks another ready task for the person."""
    row = _open(store, project_id, next_id)
    situation = assignment.Situation(store, project_id, commits=lambda _project: None)
    task = next((task for task in assignment.open_tasks(store, project_id, situation) or [] if task["jira_key"] == issue_key), None)
    if task is None:
        raise ValueError("This task is not ready and unassigned on the list.")
    chosen = {"issue_key": issue_key, "title": task["title"], "url": task["jira_url"], "size": task["size"], "due_on": task["due_on"], "reasons": ["An operator chose this task for you."]}
    rest = [other for other in json.loads(row["options_json"]) if other["issue_key"] != issue_key][:ALTERNATIVES]
    with store.connect() as db:
        others = [dict(other) for other in db.execute("SELECT * FROM planning_next_tasks WHERE project_id=? AND state='held'", (project_id,))]
        if issue_key in held_keys(others, row["person_id"], now_iso()):
            raise Conflict("This task is held for someone else at the moment.")
        db.execute("UPDATE planning_next_tasks SET issue_key=?, options_json=?, held_until=? WHERE next_id=? AND state='held'",
                   (issue_key, json.dumps([chosen, *rest]), (datetime.now(timezone.utc) + HOLD).isoformat(), next_id))


def _close(store: PlanningStore, project_id: str, next_id: str, state: str, actor: str, reason: str = "") -> None:
    store.update("planning_next_tasks", "next_id", project_id, next_id, {"state": state, "reason": reason, "decided_by": actor, "decided_at": now_iso()})


def shown(store: PlanningStore, project_id: str, row: dict[str, Any]) -> dict[str, Any]:
    """A suggestion as its person or an operator sees it."""
    merge = next((other for other in store.rows("planning_merges", project_id) if other["merge_id"] == row["merge_id"]), None)
    options_ = json.loads(row["options_json"])
    options_.sort(key=lambda task: task["issue_key"] != row["issue_key"])
    return {"next_id": row["next_id"], "options": options_, "held_until": row["held_until"], "held": row["held_until"] > now_iso(), "created_at": row["created_at"],
            "merge": {key: merge[key] for key in ("iid", "title", "url", "merged_at")} if merge else None}


def open_for(store: PlanningStore, project_id: str, person: dict[str, Any]) -> dict[str, Any] | None:
    row = next((row for row in store.rows("planning_next_tasks", project_id) if row["person_id"] == person["person_id"] and row["state"] == "held"), None)
    return shown(store, project_id, row) if row else None


def forget_old(store: PlanningStore, project_id: str) -> None:
    with store.connect() as db:
        db.execute("DELETE FROM planning_next_tasks WHERE project_id=? AND created_at<?", (project_id, _ago(KEPT_DAYS)))
        db.execute("DELETE FROM planning_merges WHERE project_id=? AND merged_at<?", (project_id, _ago(KEPT_DAYS)))
