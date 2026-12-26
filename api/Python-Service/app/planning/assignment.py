"""Who could take each open Jira issue, and writing a confirmed assignee to Jira
(.archcore/planning/planning.spec.md clauses 17-22, F3).

Every reason is written here, by code. Nothing of it reaches the external model.
"""
from __future__ import annotations

from datetime import datetime
import json
import logging
import re
from typing import Any, Callable

from infra.public_https import RemoteError
from planning import service, team
from planning.jira.client import JiraClient
from planning.store import PlanningStore, insert, new_id, now_iso
from planning.values import JIRA_KEY
from planning.velocity import Velocities

logger = logging.getLogger(__name__)
MAX_TASKS, MAX_OPTIONS = 20, 3
OPEN_LIMIT = 3  # how many open issues are enough when a velocity is off or not known

Commits = Callable[[str], list[dict[str, Any]] | None]


def commits_with_keys(project_id: str) -> list[dict[str, Any]] | None:
    """The project's last commits that name a Jira issue, or None when no Git history is stored."""
    from infra.commit_history import load_for_revision, read_range
    from telemetry.registry import default_registry

    head = default_registry().latest_ready(project_id, ("git",))
    log = read_range(load_for_revision(project_id, head), head["commit_sha"], None) if head else {"status": "unavailable"}
    if log["status"] == "unavailable":
        return None
    return [{"email": row["author_email"], "keys": keys} for row in log["commits"] if (keys := set(re.findall(JIRA_KEY, row["subject"])))]


class Situation:
    """The issues, team and figures that one round of suggestions rests on."""

    def __init__(self, store: PlanningStore, project_id: str, *, commits: Commits = commits_with_keys, now: datetime | None = None):
        self.issues = store.rows("planning_jira_issues", project_id, "issue_key")
        self.by_key = {row["issue_key"]: row for row in self.issues}
        self.people = team.members(store, project_id)
        self.areas = {row["person_id"]: team.areas_of_person(row, self.issues) for row in self.people}
        self.commits = commits(project_id)
        self.show_velocity = store.velocity_enabled(project_id)
        jira = next(iter(store.rows("planning_jira", project_id)), None)
        names = {row["jira_key"]: row["jira_name"] for row in store.rows("planning_people", project_id)}
        self.velocities = Velocities(self.issues, store.rows("planning_jira_sprints", project_id), json.loads(jira["statuses_json"]) if jira else {}, names, now)

    def open_issues(self, person: dict[str, Any]) -> list[dict[str, Any]]:
        return [row for row in self.issues if row["assignee"] == person["jira_name"] and row["category"] != "done"]

    def room(self, person: dict[str, Any]) -> tuple[float, bool, str]:
        """Work the person can still take in one period, whether that is in the velocity's unit, and the sentence about it."""
        held, share = self.open_issues(person), person["availability"] / 100
        found = self.velocities.of(person["jira_name"]) if self.show_velocity else {"enough": False}
        part = f", available {person['availability']}%" if person["availability"] < 100 else ""
        count = f"{len(held)} open {'issue' if len(held) == 1 else 'issues'}{part}"
        if not found["enough"]:
            lead = "Not enough data for a velocity; " if self.show_velocity else "Has "
            return OPEN_LIMIT * share - len(held), False, f"{lead}{count}."
        used = sum(self.velocities.size(row) for row in held)
        usual = f"{found['low']:g}" if found["low"] == found["high"] else f"{found['low']:g} to {found['high']:g}"
        text = f"Usually finishes {usual} {found['unit']} {'a sprint' if found['period'] == 'sprint' else 'in two weeks'}; has {count}"
        return found["high"] * share - used, True, f"{text} ({used:g} points)." if found["unit"] == "points" else f"{text}."

    def familiarity(self, person: dict[str, Any], issue: dict[str, Any]) -> tuple[int, str]:
        """Past work on the same epic or component, from Jira and from commits that name an issue."""
        areas = team.areas_of_issue(issue)

        def near(other: dict[str, Any]) -> int:
            if other["issue_key"] == issue["issue_key"]:
                return 0
            return 3 if issue["epic_key"] and other["epic_key"] == issue["epic_key"] else 1 if areas & team.areas_of_issue(other) else 0
        assigned = [near(row) for row in self.issues if row["assignee"] == person["jira_name"]]
        named = {key for row in self.commits or [] if person["email"] and row["email"] == person["email"] for key in row["keys"]}
        committed = [near(self.by_key[key]) for key in named if key in self.by_key and self.by_key[key]["assignee"] != person["jira_name"]]
        epic, area = sum(1 for value in assigned if value == 3), sum(1 for value in assigned if value == 1)
        touched = sum(1 for value in committed if value)
        parts = [f"{epic} in the same epic" if epic else "", f"{area} in {', '.join(sorted(areas))}" if area else "",
                 f"commits on {touched} related {'issue' if touched == 1 else 'issues'} of others" if touched else ""]
        score = min(sum(assigned) + sum(committed), 10)
        return score, f"Past work: {', '.join(part for part in parts if part)}." if score else "No related past work is known."

    def area_rank(self, person: dict[str, Any], issue: dict[str, Any]) -> tuple[int, str | None]:
        """2: the person's area. 1: the area is not known. 0: another area."""
        mine, theirs = self.areas[person["person_id"]], team.areas_of_issue(issue)
        if not mine or not theirs:
            return 1, None
        return (2, None) if mine & theirs else (0, f"Usually works in {', '.join(sorted(mine))}, not in {', '.join(sorted(theirs))}.")


def open_tasks(store: PlanningStore, project_id: str, situation: Situation) -> list[dict[str, Any]] | None:
    """Listed tasks that are ready and unassigned in Jira, in the order of the list; None without a recommendation."""
    found = service.view(store, project_id)
    if found is None:
        return None
    rejected = {row["id"] for row in found["rejected_rows"]}
    return [row for row in found["rows"] if row["jira_url"] and row["id"] not in rejected and (issue := situation.by_key.get(row["jira_key"]))
            and issue["category"] == "new" and not issue["assignee"] and all(other["category"] == "done" for other in json.loads(issue["blocked_by_json"]))]


def suggest(store: PlanningStore, project_id: str, *, commits: Commits = commits_with_keys, now: datetime | None = None) -> dict[str, Any]:
    """A person for each open task, from the top of the list down, while they have room (clause 17-19)."""
    situation = Situation(store, project_id, commits=commits, now=now)
    tasks = open_tasks(store, project_id, situation)
    people = [row for row in situation.people if row["availability"] > 0]
    room = {row["person_id"]: situation.room(row) for row in people}
    left = {identity: found[0] for identity, found in room.items()}
    rows = []
    for task in (tasks or [])[:MAX_TASKS]:
        issue = situation.by_key[task["jira_key"]]
        options = []
        for person in people:
            identity = person["person_id"]
            score, past = situation.familiarity(person, issue)
            area, elsewhere = situation.area_rank(person, issue)
            size = situation.velocities.size(issue) if room[identity][1] else 1
            options.append(((left[identity] >= size, area, score, left[identity]), size, {
                "person_id": identity, "display": person["display"], "fits": left[identity] >= size,
                "reasons": [text for text in (room[identity][2], past, elsewhere) if text]}))
        options.sort(key=lambda option: (*(-value for value in option[0]), option[2]["display"], option[2]["person_id"]))
        best = options[0] if options and options[0][2]["fits"] and options[0][0][1] else None
        if best:
            left[best[2]["person_id"]] -= best[1]
        rows.append({"issue_key": task["jira_key"], "title": task["title"], "jira_url": task["jira_url"], "size": task["size"], "due_on": task["due_on"],
                     "person_id": best[2]["person_id"] if best else None, "options": [option[2] for option in options[:MAX_OPTIONS]],
                     "note": None if best else "Nobody in this area has room for it." if options else None})
    return {"rows": rows, "total": len(tasks or []), "people": [{"person_id": row["person_id"], "display": row["display"]} for row in people],
            "velocity": situation.show_velocity, "commits_known": situation.commits is not None,
            "missing": "Make a recommendation first." if tasks is None else "Choose who belongs to the team first." if not people else None}


def assign(store: PlanningStore, project_id: str, client: JiraClient, rows: list[dict[str, str]], *, actor: str, via: str = "operator") -> list[dict[str, Any]]:
    """Write each confirmed person to Jira. Every row gets its own result, and one failure stops nothing (F3)."""
    people = {row["person_id"]: row for row in team.members(store, project_id)}
    results, stopped = [], None
    for row in rows:
        person = people.get(row["person_id"])
        if person is None:
            results.append({"issue_key": row["issue_key"], "state": "failed", "note": "This person is not on the team list any more."})
            continue
        try:
            state, note = ("failed", stopped) if stopped else _assign_one(client, row["issue_key"], person)
        except RemoteError as exc:
            state, note = "failed", str(exc)
            if exc.code == "jira_credentials":  # each further try could lock the shared account
                stopped = note
        with store.connect() as db:
            if state == "assigned":
                db.execute("UPDATE planning_jira_issues SET assignee=? WHERE project_id=? AND issue_key=?", (person["jira_name"], project_id, row["issue_key"]))
            insert(db, "planning_assignments", {"assignment_id": new_id("pas"), "project_id": project_id, "issue_key": row["issue_key"], "jira_name": person["jira_name"],
                                                "display": person["display"], "state": state, "note": note, "via": via, "actor": actor, "at": now_iso()})
        results.append({"issue_key": row["issue_key"], "state": state, "note": note})
    return results


def _assign_one(client: JiraClient, key: str, person: dict[str, Any]) -> tuple[str, str]:
    """Read the issue again first: someone may have taken or finished it since the page was loaded (clause 22)."""
    fields = client.issue(key, ("assignee", "status", "security")).get("fields") or {}
    if fields.get("security"):
        return "skipped", "This issue can't be changed from DIA."
    if holder := fields.get("assignee"):
        if holder.get("name") == person["jira_name"]:
            return "assigned", f"It was assigned to {person['display']} already."
        return "skipped", f"Someone assigned it to {holder.get('displayName') or holder.get('name')} in the meantime."
    if ((fields.get("status") or {}).get("statusCategory") or {}).get("key") == "done":
        return "skipped", "It was finished in the meantime."
    client.assign(key, person["jira_name"])
    return "assigned", f"Assigned to {person['display']}."
