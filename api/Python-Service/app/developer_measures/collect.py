"""Reads commits and merge requests for the projects that measure (.archcore/planning/developer-measures.spec.md clauses 1, 16-17).

It runs only while a project admin has the switch on. The Jira history is Planning's; ``report.py`` reads it when asked.
"""
from __future__ import annotations

import hashlib
import json
import logging
import subprocess
import threading
from typing import Any

from developer_measures import reviews, rework
from developer_measures.store import MeasuresStore, oldest
from infra.commit_history import load_for_revision
from infra.public_https import RemoteError
from modules.registry import why_off
from planning import gitlab, team
from planning.jira import connection
from planning.store import PlanningStore, now_iso

logger = logging.getLogger(__name__)
ROUND_MINUTES = 60
MAX_AT_ONCE = 3  # projects per timed run: each one starts Git
MATCHED, UNMATCHED, NOBODY = "matched", "unmatched", "nobody"
_running: set[str] = set()
_lock = threading.Lock()


class People:
    """The team list of one project, and which commit or comment belongs to whom. More than one match is no match."""

    def __init__(self, store: MeasuresStore, planning: PlanningStore, project_id: str):
        self.members = team.members(planning, project_id)
        self.chosen = {row["email"]: row["person_id"] for row in store.rows("measure_authors", project_id) if row["state"] != UNMATCHED}
        known = [[row[name] for name in ("person_id", "jira_name", "display", "email", "git_username")] for row in self.members]
        self.mark = hashlib.sha256(json.dumps([sorted(known), sorted(self.chosen.items())]).encode()).hexdigest()

    def _one(self, test) -> str | None:
        found = [row["person_id"] for row in self.members if test(row)]
        return found[0] if len(found) == 1 else None

    def of_commit(self, name: str, email: str) -> str | None:
        if email in self.chosen:
            return self.chosen[email]
        folded = name.casefold()
        return self._one(lambda row: bool(email) and (row["email"] or "").lower() == email) or (self._one(lambda row: folded in (row["display"].casefold(), row["jira_name"].casefold())) if folded else None)

    def of_account(self, username: str, name: str, emails: set[str]) -> str | None:
        found = gitlab.person_for(self.members, {"author_username": username, "author": name}, emails)
        return found["person_id"] if found else None


def code_projects(planning: PlanningStore, project_id: str) -> list[str]:
    """The DIA projects whose code history belongs to this plan: the project itself, and those whose repository it links."""
    return list(dict.fromkeys([project_id, *(row["source_project_id"] for row in planning.rows("planning_repositories", project_id) if row["source_project_id"])]))


def _agents(project_id: str, commits: list[dict[str, Any]]) -> list[int | None]:
    """1 for a commit made with a coding agent; None while the module that knows is off."""
    if why_off("handoff"):
        return [None] * len(commits)
    from handoff.attribution import AGENT_ASSISTED, AGENT_CLAIMED, annotate

    return [int(row["attribution"] in (AGENT_ASSISTED, AGENT_CLAIMED)) for row in annotate(project_id, commits)]


def read_code(store: MeasuresStore, project_id: str, code_project: str, people: People, jira_projects: list[str], *, history=load_for_revision) -> None:
    """The facts of the newest revision's commits. Without a new commit or a changed team list there is nothing to do."""
    from telemetry.registry import default_registry

    revision = default_registry().latest_ready(code_project, ("git",))
    if revision is None:
        raise RemoteError("no_code", "DIA has no Git revision of this project, so rework and bug sources can't be measured from it.")
    source, head, floor = f"git:{code_project}", revision["commit_sha"], oldest()
    before = _source(store, project_id, source)
    same_people = before.get("people") == people.mark
    if before.get("cursor") == head and same_people:
        return _done(store, project_id, source, code_project, head, people.mark, before["since"])
    data = history(code_project, revision)
    if data is None:
        raise RemoteError("no_history", "DIA has the code of this project but not its history. Sync its Git source again.")
    seen = {row["sha"] for row in store.rows("measure_commits", project_id) if row["repository"] == code_project} if same_people else set()

    def keys(commit: dict[str, Any]) -> list[str]:
        return [key for key in commit["keys"] if key.rpartition("-")[0] in jira_projects]
    commits, facts = rework.read_facts(data, head, since=floor, seen=seen, wanted=lambda commit: bool(people.of_commit(commit["name"], commit["email"]) or keys(commit)))
    authors: dict[str, dict[str, Any]] = {}
    for commit in commits:
        if commit["email"] and commit["email"] not in people.chosen and people.of_commit(commit["name"], commit["email"]) is None:
            row = authors.setdefault(commit["email"], {"name": commit["name"], "commits": 0, "seen_at": commit["at"]})
            row["commits"] += 1
    agents = _agents(code_project, facts)
    if not store.settings(project_id)["enabled"]:  # switched off while this ran
        return
    with store.connect() as db:
        if not same_people:
            _reassign(db, project_id, code_project, people, {commit["sha"] for commit in commits})
        for fact, agent in zip(facts, agents):
            person = people.of_commit(fact["name"], fact["email"])
            db.execute("INSERT OR REPLACE INTO measure_commits VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                project_id, code_project, fact["sha"], person, fact["at"], fact["subject"], json.dumps(keys(fact)), fact["added"], int(fact["bulk"]), agent, json.dumps(fact["origins"]), fact["email"] if person else None))
        for commit in commits:  # a choice stays while its author still commits
            if commit["email"] in people.chosen:
                db.execute("UPDATE measure_authors SET seen_at=MAX(seen_at, ?) WHERE project_id=? AND email=?", (commit["at"], project_id, commit["email"]))
        for email, row in authors.items():
            db.execute("INSERT INTO measure_authors VALUES(?, ?, ?, ?, ?, NULL, ?) ON CONFLICT(project_id, email) DO UPDATE SET name=excluded.name, commits=MAX(commits, excluded.commits), seen_at=excluded.seen_at",
                       (project_id, email, row["name"], row["commits"], UNMATCHED, row["seen_at"]))
    since = min(filter(None, [before.get("since"), *(commit["at"] for commit in commits)]), default=floor)
    _done(store, project_id, source, code_project, head, people.mark, max(since, floor))


def _reassign(db, project_id: str, code_project: str, people: People, read_again: set[str]) -> None:
    """The team list or an author's match changed: commits that are read again start over, and older ones follow the
    admin's choice for their address."""
    db.execute("DELETE FROM measure_authors WHERE project_id=? AND state=?", (project_id, UNMATCHED))
    where = "project_id=? AND repository=?"
    db.executemany(f"DELETE FROM measure_commits WHERE {where} AND sha=?", [(project_id, code_project, sha) for sha in read_again])
    for email, person in people.chosen.items():
        if person:
            db.execute(f"UPDATE measure_commits SET person_id=? WHERE {where} AND email=?", (person, project_id, code_project, email))
        else:
            db.execute(f"DELETE FROM measure_commits WHERE {where} AND email=? AND keys_json='[]'", (project_id, code_project, email))
            db.execute(f"UPDATE measure_commits SET person_id=NULL, email=NULL WHERE {where} AND email=?", (project_id, code_project, email))


def read_merges(store: MeasuresStore, planning: PlanningStore, repository: dict[str, Any], people: People, *, send=None) -> None:
    project_id, source = repository["project_id"], f"gitlab:{repository['repository_id']}"
    before, floor = _source(store, project_id, source), oldest()
    client = gitlab.client_for(planning, repository, send=send)
    if before.get("people") not in (None, people.mark):  # someone joined or was matched: count again for the new list
        client.check()  # what was read stays while GitLab does not answer
        with store.connect() as db:
            db.execute("DELETE FROM measure_merges WHERE project_id=? AND repository_id=?", (project_id, repository["repository_id"]))
        before = {}

    def person_for(username: str, name: str, iid: int | None) -> str | None:
        return people.of_account(username, name, client.commit_emails(iid) if iid else set())
    cursor = reviews.read(store, repository, client, since=max(before.get("cursor") or floor, floor), floor=floor, person_for=person_for)
    _done(store, project_id, source, repository["repository"], cursor or before.get("cursor"), people.mark, before.get("since") or floor)


def _source(store: MeasuresStore, project_id: str, source: str) -> dict[str, Any]:
    return next((row for row in store.rows("measure_sources", project_id) if row["source"] == source), {})


def _done(store: MeasuresStore, project_id: str, source: str, label: str, cursor: str | None, people: str, since: str | None) -> None:
    with store.connect() as db:
        db.execute("INSERT OR REPLACE INTO measure_sources VALUES(?, ?, ?, ?, ?, ?, ?, NULL)", (project_id, source, label, cursor, people, since, now_iso()))


def _failed(store: MeasuresStore, project_id: str, source: str, label: str, exc: Exception) -> None:
    text = str(exc) if isinstance(exc, RemoteError) else "This source could not be read. The next round tries again."
    if not isinstance(exc, RemoteError):
        logger.warning("developer_measures_failed project=%s source=%s error_type=%s", project_id, source, type(exc).__name__)
    with store.connect() as db:
        db.execute("INSERT INTO measure_sources(project_id, source, label, last_error) VALUES(?, ?, ?, ?) ON CONFLICT(project_id, source) DO UPDATE SET last_error=excluded.last_error", (project_id, source, label, text))


def forget(store: MeasuresStore, planning: PlanningStore, project_id: str) -> None:
    store.forget(project_id, {row["person_id"] for row in team.members(planning, project_id)})


def collect(store: MeasuresStore, planning: PlanningStore, project_id: str, *, send=None, history=load_for_revision) -> None:
    """One round for one project. A source that can't be read shows its reason and doesn't stop the others."""
    if not store.settings(project_id)["enabled"]:
        return
    forget(store, planning, project_id)
    people, jira, repositories = People(store, planning, project_id), connection.read(planning, project_id), planning.rows("planning_repositories", project_id)
    code = code_projects(planning, project_id)
    current = {f"git:{name}" for name in code} | {f"gitlab:{row['repository_id']}" for row in repositories}
    with store.connect() as db:  # a repository that is no longer linked
        for row in db.execute("SELECT source FROM measure_sources WHERE project_id=?", (project_id,)).fetchall():
            if row["source"] not in current:
                kind, _, name = row["source"].partition(":")
                db.execute("DELETE FROM measure_sources WHERE project_id=? AND source=?", (project_id, row["source"]))
                table, column = ("measure_commits", "repository") if kind == "git" else ("measure_merges", "repository_id")
                db.execute(f"DELETE FROM {table} WHERE project_id=? AND {column}=?", (project_id, name))
    for name in code:
        if not store.settings(project_id)["enabled"]:  # switched off while this ran
            return
        try:
            read_code(store, project_id, name, people, jira["project_keys"] if jira else [], history=history)
        except (RemoteError, OSError, subprocess.SubprocessError, ValueError) as exc:
            _failed(store, project_id, f"git:{name}", name, exc)
    for row in repositories:
        try:
            read_merges(store, planning, row, people, send=send)
        except Exception as exc:  # noqa: BLE001 — shown on the page; the next round tries again
            _failed(store, project_id, f"gitlab:{row['repository_id']}", row["repository"], exc)


def start_round(store: MeasuresStore, planning: PlanningStore, project_id: str, *, send=None) -> bool:
    """Collect in a thread of its own; False while a round of this project runs."""
    with _lock:
        if project_id in _running:
            return False
        _running.add(project_id)

    def work() -> None:
        try:
            collect(store, planning, project_id, send=send)
        finally:
            with _lock:
                _running.discard(project_id)
            with store.connect() as db:
                db.execute("UPDATE measure_settings SET last_round_at=? WHERE project_id=?", (now_iso(), project_id))
    threading.Thread(target=work, name=f"developer-measures-{project_id}", daemon=True).start()
    return True


def running(project_id: str) -> bool:
    with _lock:
        return project_id in _running


def collect_due() -> None:
    store, planning = MeasuresStore(), PlanningStore()
    for project_id in store.projects():  # also where the switch is off: what was read before must not stay longer
        forget(store, planning, project_id)
    for project_id in store.due(oldest(ROUND_MINUTES / 1_440))[:MAX_AT_ONCE]:
        start_round(store, planning, project_id)
