"""The figures of each person, computed when an admin asks (.archcore/planning/developer-measures.spec.md clauses 2-15).

There is no combined score, and nothing outside this package may read these figures.
"""
from __future__ import annotations

from collections import Counter
import json
from typing import Any

from developer_measures import bug_origin, outcomes, rework
from developer_measures.collect import NOBODY, UNMATCHED, code_projects, forget, running
from developer_measures.store import KEPT_DAYS, MeasuresStore, oldest
from planning import team
from planning.store import PlanningStore

ENOUGH_TASKS = 5
PERIODS = (30, 90, KEPT_DAYS)
KINDS = ("task", "commit", "merge")
# What every member of the project is told while the measures are on. It holds no figure.
NOTICE = ("Tasks you finished, and tasks that were rejected, reopened or sent back while they were assigned to you", "Your commits that name a task, and which of them were made with a coding agent", "How many of your lines you changed again within 30 days",
          "How many comments others wrote on your merge requests, and how many you wrote on theirs", "Bugs that an admin traced to one of your commits")


class Report:
    """The figures of one project over the last ``days`` days."""

    def __init__(self, store: MeasuresStore, planning: PlanningStore, project_id: str, days: int):
        forget(store, planning, project_id)
        since = oldest(days)
        jira = next(iter(planning.rows("planning_jira", project_id)), None)
        self.store, self.planning, self.project_id, self.settings = store, planning, project_id, store.settings(project_id)
        self.statuses: dict[str, dict[str, str]] = json.loads(jira["statuses_json"]) if jira else {}
        self.members = team.members(planning, project_id)
        issues = planning.rows("planning_jira_issues", project_id)
        self.types = {row["issue_key"]: row["type"] for row in issues}
        ids = {row["jira_name"]: row["person_id"] for row in self.members}
        names = {row["jira_key"]: row["jira_name"] for row in planning.rows("planning_people", project_id)}
        self.tasks = outcomes.outcomes(issues, self.statuses, self.settings, names, since)
        for row in self.tasks:
            row["person_id"] = ids.get(row.pop("person"))
            row["finished"] = row["finished"] and {"at": row["finished"]["at"], "person_id": ids.get(row["finished"]["person"])}
        self.commits = [row for row in store.rows("measure_commits", project_id, "at DESC") if row["at"] >= since]
        self.merges = [row for row in store.rows("measure_merges", project_id, "merged_at DESC") if row["merged_at"] >= since]
        self.bugs = bug_origin.bugs(store, project_id, self.tasks, self.types, set(self.settings["bug_types"]))
        self.excluded = {(row["person_id"], row["kind"], row["ref"]): row for row in store.rows("measure_exclusions", project_id)}

    def _kept(self, person: str, kind: str, ref: str) -> bool:
        return (person, kind, ref) not in self.excluded

    def of(self, person: str) -> dict[str, Any]:
        """The figures, each with what is behind it."""
        tasks = [row for row in self.tasks if row["person_id"] == person]
        finished = [row for row in self.tasks if row["finished"] and row["finished"]["person_id"] == person]
        commits = [row for row in self.commits if row["person_id"] == person]
        merges = [row for row in self.merges if row["person_id"] == person]
        bugs = [row for row in self.bugs if row["decision"] and row["decision"]["state"] == bug_origin.CONFIRMED and row["decision"]["person_id"] == person]
        counted, ended = [row for row in tasks if self._kept(person, "task", row["key"])], [row for row in finished if self._kept(person, "task", row["key"])]
        own = [row for row in commits if self._kept(person, "commit", _commit(row))]
        reviewed = [row for row in merges if self._kept(person, "merge", _merge(row))]
        again = rework.rework(own)
        failed = Counter(row["reason"] for row in counted if row["result"] == "failed")
        given = [(row, count) for row in self.merges if (count := json.loads(row["given_json"]).get(person))]
        agents = [row["agent"] for row in own if row["agent"] is not None]
        points = [row["points"] for row in ended if row["points"]]
        return {
            "enough": len(counted) >= ENOUGH_TASKS, "tasks": len(counted), "evidence": {"tasks": tasks, "finished": finished, "commits": commits, "merges": merges, "bugs": bugs}, "rework": again,
            "figures": {
                "finished": len(ended), "points": round(sum(points), 1) if points else None, "commits": sum(bool(json.loads(row["keys_json"])) for row in own), "agent_commits": sum(agents) if agents else None,
                "succeeded": len(counted) - sum(failed.values()), "failed": sum(failed.values()), "failed_by": dict(failed), "failed_finished_later": sum(row["finished_later"] for row in counted if row["result"] == "failed"),
                "rework_share": again["share"], "rewritten": again["rewritten"], "added": again["added"], "bugs": len(bugs),
                "comments": sum(row["comments"] for row in reviewed), "threads": sum(row["threads"] for row in reviewed), "merges": len(reviewed), "lines": sum(row["lines"] for row in reviewed),
                "comments_given": sum(count for _row, count in given), "merges_commented": len(given)}}

    def table(self) -> list[dict[str, Any]]:
        """One row per person, by name. Under five results a person's row holds no figure."""
        rows = []
        for person in self.members:
            found = self.of(person["person_id"])
            rows.append({"person_id": person["person_id"], "display": person["display"], "tasks": found["tasks"], "figures": found["figures"] if found["enough"] else None})
        return rows


def _commit(row: dict[str, Any]) -> str:
    return f"{row['repository']}:{row['sha']}"


def _merge(row: dict[str, Any]) -> str:
    return f"{row['repository_id']}:{row['iid']}"


def overview(store: MeasuresStore, planning: PlanningStore, project_id: str, days: int) -> dict[str, Any]:
    settings = store.settings(project_id)
    jira = next(iter(planning.rows("planning_jira", project_id)), None)
    statuses = json.loads(jira["statuses_json"]) if jira else {}
    types = sorted({row["type"] for row in planning.rows("planning_jira_issues", project_id) if row["type"]})
    answer = {"settings": settings, "statuses": [{"id": identity, "name": status.get("name") or identity, "category": status.get("category")} for identity, status in statuses.items()], "types": types,
              "jira": bool(jira), "days": days, "periods": list(PERIODS), "running": running(project_id)}
    if not settings["enabled"]:
        return answer
    report = Report(store, planning, project_id, days)
    links = planning.rows("planning_repositories", project_id)
    names = {row["person_id"]: row["display"] for row in report.members}
    return answer | {
        "people": report.table(), "bugs": report.bugs, "names": names,
        "authors": [{key: row[key] for key in ("email", "name", "commits", "state", "person_id")} for row in store.rows("measure_authors", project_id, "commits DESC, email")],
        "sources": [{key: row[key] for key in ("source", "label", "since", "last_done_at", "last_error")} for row in store.rows("measure_sources", project_id, "source")],
        # Their merges are read, but DIA has no code history of a repository that was linked by address.
        "without_code": [row["repository"] for row in links if not row["source_project_id"] and row["repository"] not in _identities(code_projects(planning, project_id))]}


def _identities(projects: list[str]) -> set[str]:
    from telemetry.registry import default_registry

    return {str(row["repository"]).lower() for row in default_registry().list_git_sources() if row["project_id"] in projects}


def person(store: MeasuresStore, planning: PlanningStore, project_id: str, person_id: str, days: int) -> dict[str, Any]:
    """What is behind the figures of one person. Raises KeyError for someone who is not on the team list."""
    report = Report(store, planning, project_id, days)
    member = next((row for row in report.members if row["person_id"] == person_id), None)
    if member is None:
        raise KeyError(person_id)
    found = report.of(person_id)
    behind, again = found["evidence"], found["rework"]["by_commit"]

    def shown(kind: str, ref: str, row: dict[str, Any]) -> dict[str, Any]:
        exclusion = report.excluded.get((person_id, kind, ref))
        return {"kind": kind, "ref": ref, **row, "excluded": {key: exclusion[key] for key in ("exclusion_id", "reason", "actor", "at")} if exclusion else None}
    tasks = {row["key"]: row for row in [*behind["tasks"], *behind["finished"]]}
    return {
        "person_id": person_id, "display": member["display"], "days": days, "enough": found["enough"], "tasks_counted": found["tasks"], "figures": found["figures"] if found["enough"] else None,
        "tasks": [shown("task", row["key"], {key: row[key] for key in ("key", "title", "points", "at", "finished_later")} | {
            # Someone else can have failed a task that this person finished later.
            "result": row["result"] if row["person_id"] == person_id else "finished", "reason": row["reason"] if row["person_id"] == person_id else None}) for row in tasks.values()],
        "commits": [shown("commit", _commit(row), {key: row[key] for key in ("repository", "sha", "at", "subject", "added")} | {
            "bulk": bool(row["bulk"]), "agent": None if row["agent"] is None else bool(row["agent"]), "keys": json.loads(row["keys_json"]), "rewritten": again.get(_commit(row), 0)}) for row in behind["commits"]],
        "merges": [shown("merge", _merge(row), {key: row[key] for key in ("iid", "title", "url", "merged_at", "comments", "threads", "lines")}) for row in behind["merges"]],
        "bugs": [{key: row[key] for key in ("issue_key", "title", "fixed_at", "decision")} for row in behind["bugs"]]}


def exclude(store: MeasuresStore, planning: PlanningStore, project_id: str, person_id: str, kind: str, ref: str, reason: str, *, actor: str) -> None:
    found = person(store, planning, project_id, person_id, KEPT_DAYS)
    if not any(row["ref"] == ref for row in found[f"{kind}s"]):
        raise KeyError(ref)
    store.exclude(project_id, person_id, kind, ref, reason, actor=actor)


def choose_author(store: MeasuresStore, planning: PlanningStore, project_id: str, email: str, person_id: str | None) -> None:
    """Say whose commits these are, or that the author is not on this team. The next round counts them."""
    if person_id and person_id not in {row["person_id"] for row in team.members(planning, project_id)}:
        raise KeyError(person_id)
    with store.connect() as db:
        if not db.execute("UPDATE measure_authors SET state=?, person_id=? WHERE project_id=? AND email=?", ("matched" if person_id else NOBODY, person_id, project_id, email)).rowcount:
            raise KeyError(email)


__all__ = ["KINDS", "NOTICE", "PERIODS", "UNMATCHED", "choose_author", "exclude", "overview", "person"]
