"""Copies the issues behind a project's links from Jira (.archcore/planning/planning.spec.md clauses 14-16, F2).

A full sync once a day finds issues that left a link; in between only changed issues are read. Descriptions and comments
are never requested. An issue with a security level is left out, and removed when it gets one later.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any

from infra.public_https import RemoteError
from planning import team, values
from planning.jira.client import FIELDS, JiraClient, without_order
from planning.jira.connection import find_fields
from planning.jira.links import LinkRefused, resolve
from planning.store import PlanningStore, insert, now_iso

logger = logging.getLogger(__name__)
KEEP_DAYS = 180
FULL_EVERY = timedelta(hours=24)
OVERLAP_MINUTES = 15
MAX_NAMED_KEYS = 500
NAMED = "named"  # issues that a roadmap item or a request names


def utc(value: Any) -> str | None:
    """Jira writes ``2027-01-05T10:00:00.000+0000``."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat(timespec="seconds")
    except ValueError:
        return None


def history_of(issue: dict[str, Any]) -> list[list[Any]]:
    """Status and assignee changes, oldest first: [time, "status" or "assignee", from, to]."""
    found = []
    for entry in (issue.get("changelog") or {}).get("histories") or []:
        at = utc(entry.get("created"))
        for item in entry.get("items") or []:
            if at and item.get("field") in ("status", "assignee"):
                found.append([at, item["field"], item.get("from"), item.get("to")])
    return sorted(found, key=lambda row: row[0])


def _blockers(issue: dict[str, Any], direction: str, words: str) -> list[dict[str, str]]:
    found = []
    for link in (issue.get("fields") or {}).get("issuelinks") or []:
        other, kind = link.get(direction), link.get("type") or {}
        if isinstance(other, dict) and words in str(kind.get("inward" if direction == "inwardIssue" else "outward") or "").lower():
            category = (((other.get("fields") or {}).get("status") or {}).get("statusCategory") or {}).get("key") or "new"
            found.append({"key": str(other.get("key") or ""), "category": str(category)})
    return found


def row_of(issue: dict[str, Any], fields: dict[str, str | None], link_ids: list[str]) -> dict[str, Any]:
    """The stored row of an issue."""
    found = issue.get("fields") or {}
    status, assignee = found.get("status") or {}, found.get("assignee") or {}
    points = found.get(fields["points"]) if fields.get("points") else None
    releases = sorted(str(row["releaseDate"]) for row in found.get("fixVersions") or [] if row.get("releaseDate") and not row.get("released"))
    return {"issue_key": str(issue["key"]), "title": str(found.get("summary") or issue["key"])[:300], "type": str((found.get("issuetype") or {}).get("name") or ""),
            "status_id": str(status.get("id") or ""), "status": str(status.get("name") or ""), "category": str((status.get("statusCategory") or {}).get("key") or "new"),
            "priority": values.priority_of(str((found.get("priority") or {}).get("name") or "")), "assignee": assignee.get("name"),
            "points": float(points) if isinstance(points, (int, float)) and not isinstance(points, bool) and 0 < points < 1_000 else None,
            "epic_key": found.get(fields["epic"]) if fields.get("epic") and isinstance(found.get(fields["epic"]), str) else None,
            "components_json": json.dumps([str(row.get("name")) for row in found.get("components") or [] if row.get("name")][:20]),
            "labels_json": json.dumps([str(label) for label in found.get("labels") or []][:30]), "created_at": utc(found.get("created")), "updated_at": utc(found.get("updated")),
            "resolved_at": utc(found.get("resolutiondate")), "due_on": found.get("duedate") or (releases[0] if releases else None),
            "blocked_by_json": json.dumps(_blockers(issue, "inwardIssue", "blocked by")), "blocks_json": json.dumps(_blockers(issue, "outwardIssue", "blocks")),
            "history_json": json.dumps(history_of(issue)), "link_ids_json": json.dumps(sorted(link_ids)), "seen_at": now_iso()}


def people_of(issues: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The assignees by their Jira name. The key is what the change history uses for the same person."""
    found = {}
    for issue in issues:
        person = (issue.get("fields") or {}).get("assignee") or {}
        if person.get("name"):
            found[str(person["name"])] = {"jira_key": person.get("key") or person["name"], "display": str(person.get("displayName") or person["name"])[:200],
                                          "email": str(person.get("emailAddress") or "").strip().lower()[:254] or None}
    return found


def named_keys(store: PlanningStore, project_id: str, client: JiraClient) -> list[str]:
    keys = {row["jira_key"] for table in ("planning_items", "planning_requests") for row in store.rows(table, project_id) if row["jira_key"]}
    return sorted(key for key in keys if key.rpartition("-")[0] in client.projects)[:MAX_NAMED_KEYS]


def sync(store: PlanningStore, project_id: str, client: JiraClient, *, full: bool = True) -> dict[str, Any]:
    """Read every link. A link that fails keeps its rows and shows its reason; a refused token stops the sync."""
    connection = store.rows("planning_jira", project_id)[0]
    full = full or not connection["last_full_at"] or datetime.fromisoformat(connection["last_full_at"]) < datetime.now(timezone.utc) - FULL_EVERY
    store.update("planning_jira", "project_id", project_id, project_id, {"last_try_at": now_iso()})
    started, fields = now_iso(), json.loads(connection["fields_json"])
    links = store.rows("planning_jira_links", project_id)
    statuses = json.loads(connection["statuses_json"])
    try:
        if full or not statuses:
            fields, statuses = find_fields(client.fields()), client.statuses()
        keys = named_keys(store, project_id, client)
        jobs = [(NAMED, f"key in ({', '.join(keys)})", not full)] if keys else []
        if not full:  # a key someone named since then may point to an issue that has not changed for months
            known = {row["issue_key"] for row in store.rows("planning_jira_issues", project_id)}
            jobs += [(NAMED, f"key in ({', '.join(new)})", False)] if (new := [key for key in keys if key not in known]) else []
        failed: set[str] = set()
        for link in links:
            try:
                if full:
                    found = resolve(client, link["kind"], link["ref"], fields["epic"])
                    fields["points"] = found.get("points_field") or fields["points"]
                    link |= {"label": found["label"], "jql": found["jql"], "board_id": found.get("board_id")}
                jobs.append((link["link_id"], link["jql"], not full))
            except (RemoteError, LinkRefused, KeyError, TypeError, ValueError) as exc:
                _stop_when_down(exc)
                failed.add(link["link_id"])
                link["error"] = str(exc) if isinstance(exc, (RemoteError, LinkRefused)) else "Jira returned an answer DIA doesn't understand."
        rows, secured, people = _issues(client, jobs, fields, failed, links, connection)
        sprints = [row | {"board_id": link["board_id"]} for link in links if link["board_id"] and link["link_id"] not in failed for row in client.sprints(link["board_id"])]
    except RemoteError as exc:
        # A refused token is not tried again by itself: repeated failures can lock the shared account.
        store.update("planning_jira", "project_id", project_id, project_id, {"last_error": str(exc), "paused": int(exc.code == "jira_credentials")})
        raise
    _store(store, project_id, rows, secured, sprints, links, failed, full)
    team.meet(store, project_id, people)
    errors = [link["error"] for link in links if link["link_id"] in failed]
    store.update("planning_jira", "project_id", project_id, project_id, {
        "last_sync_at": started, **({"last_full_at": started, "left_out": len(secured)} if full else {}), "last_error": errors[0] if errors else None, "paused": 0,
        "fields_json": json.dumps(fields), "statuses_json": json.dumps(statuses)})
    return {"issues": len(rows), "left_out": len(secured), "failed_links": len(failed)}


def _stop_when_down(exc: Exception) -> None:
    if isinstance(exc, RemoteError) and exc.code in ("jira_busy", "unreachable", "host_unresolved", "host_blocked", "certificate"):
        raise exc


def _issues(client: JiraClient, jobs: list[tuple[str, str, bool]], fields: dict[str, str | None], failed: set[str], links: list[dict[str, Any]],
            connection: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], set[str], dict[str, dict[str, Any]]]:
    issues: dict[str, tuple[dict[str, Any], list[str]]] = {}
    secured: set[str] = set()
    kept = f"(statusCategory != Done OR updated >= -{KEEP_DAYS}d)"
    changed = ""
    if any(only_changed for _link, _jql, only_changed in jobs):
        minutes = int((datetime.now(timezone.utc) - datetime.fromisoformat(connection["last_sync_at"])).total_seconds() // 60) + OVERLAP_MINUTES
        changed = f" AND updated >= -{minutes}m"
    asked = (*FIELDS, *(field for field in (fields["points"], fields["epic"]) if field))
    for link_id, jql, only_changed in jobs:
        try:
            for issue in client.search(f"({without_order(jql)}) AND {kept}{changed if only_changed else ''}", asked):
                if (issue.get("fields") or {}).get("security"):
                    secured.add(issue["key"])
                else:
                    issues.setdefault(issue["key"], (issue, []))[1].append(link_id)
        except RemoteError as exc:
            _stop_when_down(exc)
            failed.add(link_id)
            for link in links:
                if link["link_id"] == link_id:
                    link["error"] = str(exc)
    return {key: row_of(issue, fields, link_ids) for key, (issue, link_ids) in issues.items()}, secured, people_of([issue for issue, _links in issues.values()])


def _store(store: PlanningStore, project_id: str, rows: dict[str, dict[str, Any]], secured: set[str], sprints: list[dict[str, Any]],
           links: list[dict[str, Any]], failed: set[str], full: bool) -> None:
    old_enough = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    with store.connect() as db:
        before = {row["issue_key"]: json.loads(row["link_ids_json"]) for row in
                  db.execute("SELECT issue_key, link_ids_json FROM planning_jira_issues WHERE project_id=?", (project_id,))}
        for key, row in rows.items():
            # A changed issue was found through some links only; those of the last full sync still hold it.
            kept = [link for link in before.get(key, []) if not full or link in failed]
            row["link_ids_json"] = json.dumps(sorted({*json.loads(row["link_ids_json"]), *kept}))
        gone = {key for key, held in before.items() if key not in rows and not set(held) & failed} if full else set()
        for key in {*rows, *secured, *gone}:
            db.execute("DELETE FROM planning_jira_issues WHERE project_id=? AND issue_key=?", (project_id, key))
        for row in rows.values():
            insert(db, "planning_jira_issues", {"project_id": project_id, **row})
        db.execute("DELETE FROM planning_jira_issues WHERE project_id=? AND category='done' AND COALESCE(resolved_at, updated_at) < ?", (project_id, old_enough))
        for link in links:
            db.execute("UPDATE planning_jira_links SET label=?, jql=?, board_id=?, error=? WHERE link_id=?",
                       (link["label"], link["jql"], link["board_id"], link["error"] if link["link_id"] in failed else None, link["link_id"]))
        boards = {str(row["board_id"]) for row in sprints}
        for board in boards:
            db.execute("DELETE FROM planning_jira_sprints WHERE project_id=? AND board_id=?", (project_id, board))
        for row in sprints:
            insert(db, "planning_jira_sprints", {"project_id": project_id, "board_id": str(row["board_id"]), "sprint_id": str(row.get("id")), "name": str(row.get("name") or ""),
                                                 "state": str(row.get("state") or ""), "start_at": utc(row.get("startDate")), "end_at": utc(row.get("completeDate")) or utc(row.get("endDate"))})
