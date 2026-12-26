"""One list of what the project could do next: roadmap items, Jira issues, requests and the problems DIA found
(.archcore/planning/planning.spec.md clause 7)."""
from __future__ import annotations

from datetime import date, timedelta
import hashlib
import json
import logging
from typing import Any, Callable

from modules.registry import ModuleOff, require_on
from planning import priority
from planning.store import PlanningStore

logger = logging.getLogger(__name__)

MAX_EVIDENCE = 40
MAX_ROWS = 200
HORIZON_DAYS = 14
_SOURCE_ORDER = {"roadmap": 0, "jira": 1, "request": 2, "evidence": 3}
_STATUS_OF_CATEGORY = {"new": "todo", "indeterminate": "in_progress"}
_PRIORITY_ORDER = {"highest": 0, "high": 1, "medium": 2, "low": 3, None: 4}


def collect_evidence(project_id: str) -> dict[str, Any]:
    """The improvement plan's evidence: open check-ins, gate findings, Sentry issues and more. Raises ModuleOff."""
    require_on("check-ins")
    from checkins.plan_evidence import Sources, collect_pack, parse_period
    from checkins.store import CheckInStore

    return collect_pack(project_id, parse_period(None, None), Sources(CheckInStore()))


def _candidate(identity: str, source: str, row: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {"id": identity, "source": source, "title": row["title"], "detail": row.get("detail") or "", "status": row.get("status") or "todo",
            "start_on": row.get("start_on"), "due_on": row.get("due_on"), "size": row.get("size"), "priority": row.get("priority"),
            "jira_key": row.get("jira_key"), "goal_ids": [row["goal_id"]] if row.get("goal_id") else [], "owner": row.get("owner") or "",
            "evidence_score": None, "evidence_count": 0, "merged": [], "blocked_by": row.get("blocked_by") or [], **more}


def _merge(group: list[dict[str, Any]]) -> dict[str, Any]:
    """Several records of one task. The roadmap leads; for dates, priority and goals the most urgent value counts."""
    group = sorted(group, key=lambda row: (_SOURCE_ORDER[row["source"]], row["id"]))
    first = dict(group[0])
    first["merged"] = [{"id": row["id"], "source": row["source"], "title": row["title"]} for row in group[1:]]
    first["goal_ids"] = sorted({goal for row in group for goal in row["goal_ids"]})
    first["due_on"] = min((row["due_on"] for row in group if row["due_on"]), default=None)
    first["priority"] = min((row["priority"] for row in group), key=_PRIORITY_ORDER.__getitem__)
    first["evidence_score"] = max((row["evidence_score"] for row in group if row["evidence_score"] is not None), default=None)
    first["evidence_count"] = sum(row["evidence_count"] for row in group)
    first["blocked_by"] = sorted({key for row in group for key in row["blocked_by"]})
    for field in ("size", "jira_key", "owner", "detail"):
        first[field] = next((row[field] for row in group if row[field]), first[field])
    if any(row["status"] == "in_progress" for row in group):
        first["status"] = "in_progress"
    return first


def merge(candidates: list[dict[str, Any]], duplicates: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Records with the same Jira key, or that a person confirmed as duplicates, count once."""
    parent = {row["id"]: row["id"] for row in candidates}

    def root(identity: str) -> str:
        while parent[identity] != identity:
            identity = parent[identity]
        return identity

    by_key: dict[str, str] = {}
    pairs = [(row["id"], by_key.setdefault(row["jira_key"], row["id"])) for row in candidates if row["jira_key"]]
    for left, right in [*pairs, *((a, b) for a, b in duplicates if a in parent and b in parent)]:
        parent[root(left)] = root(right)
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in candidates:
        groups.setdefault(root(row["id"]), []).append(row)
    return [_merge(group) for group in groups.values()]


def capacity_days(rows: list[dict[str, Any]], today: date) -> float | None:
    """Working days available in the next two weeks. An entry that covers only a part of them counts for that part."""
    end = today + timedelta(days=HORIZON_DAYS - 1)
    total, found = 0.0, False
    for row in rows:
        first, last = date.fromisoformat(row["starts_on"]), date.fromisoformat(row["ends_on"])
        overlap = (min(last, end) - max(first, today)).days + 1
        if overlap > 0:
            total, found = total + row["days"] * overlap / ((last - first).days + 1), True
    return round(total, 1) if found else None


def jira_rows(store: PlanningStore, project_id: str) -> list[dict[str, Any]]:
    """What the ranking uses of each stored Jira issue."""
    return [{key: row[key] for key in ("issue_key", "title", "type", "category", "priority", "points", "due_on", "epic_key")} | {
        "blocked_by": sorted(other["key"] for other in json.loads(row["blocked_by_json"]) if other["category"] != "done")}
        for row in store.rows("planning_jira_issues", project_id, "issue_key")]


def _jira_candidates(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Open issues. An epic is a container for its issues, not a task."""
    epics = {row["epic_key"] for row in rows if row["epic_key"]}
    return [_candidate(f"jira:{row['issue_key']}", "jira", {
        "title": row["title"], "status": _STATUS_OF_CATEGORY.get(row["category"], "todo"), "due_on": row["due_on"], "priority": row["priority"],
        "size": f"{row['points']:g}p" if row["points"] else None, "jira_key": row["issue_key"], "blocked_by": row["blocked_by"]}, origin=row["type"], section="")
        for row in rows if row["category"] != "done" and row["issue_key"] not in epics and row["type"].lower() != "epic"]


def _jira_coverage(store: PlanningStore, project_id: str) -> dict[str, Any]:
    connection = next(iter(store.rows("planning_jira", project_id)), None)
    if connection is None:
        return {"status": "off"}
    known = {"last_sync_at": connection["last_sync_at"], "left_out": connection["left_out"]}
    if connection["last_error"] or not connection["last_sync_at"]:
        return known | {"status": "unavailable", "reason": connection["last_error"] or "Jira has not been read yet."}
    return known | {"status": "ok"}


def local_inputs(store: PlanningStore, project_id: str) -> dict[str, Any]:
    """Everything people entered or confirmed that changes the ranking."""
    confirmed = [row for row in store.rows("planning_suggestions", project_id) if row["status"] == "confirmed"]
    roadmaps = {row["roadmap_id"]: row["name"] for row in store.rows("planning_roadmaps", project_id)}
    return {"items": [row | {"roadmap": roadmaps.get(row["roadmap_id"], "")} for row in store.rows("planning_items", project_id, "roadmap_id, position")],
            "requests": store.rows("planning_requests", project_id), "goals": store.rows("planning_goals", project_id),
            "capacity": store.rows("planning_capacity", project_id), "jira": jira_rows(store, project_id),
            "goal_links": sorted((row["candidate_id"], row["target_id"]) for row in confirmed if row["kind"] == "goal"),
            "duplicates": sorted((row["candidate_id"], row["target_id"]) for row in confirmed if row["kind"] == "duplicate")}


def prompt_inputs(store: PlanningStore, project_id: str) -> dict[str, Any]:
    """The inputs with the names of the team, which are removed from every prompt."""
    return local_inputs(store, project_id) | {"people": [name for row in store.rows("planning_people", project_id) for name in (row["display"], row["jira_name"])]}


def inputs_hash(inputs: dict[str, Any]) -> str:
    """Changes when an input does. Times and authors are left out: they change nothing in the ranking."""
    kept = {name: [{key: value for key, value in row.items() if not key.endswith(("_at", "_by"))} if isinstance(row, dict) else row
                   for row in rows] for name, rows in inputs.items()}
    return hashlib.sha256(json.dumps(kept, sort_keys=True).encode()).hexdigest()[:32]


def rejected(decisions: list[dict[str, Any]]) -> set[str]:
    """Candidates whose newest accept, reject or reopen is a reject. ``decisions`` are newest first."""
    states: dict[str, str] = {}
    for row in decisions:
        if row["action"] != "move":
            states.setdefault(row["candidate_id"], row["action"])
    return {candidate for candidate, action in states.items() if action == "reject"}


def build(store: PlanningStore, project_id: str, *, today: date,
          evidence: Callable[[str], dict[str, Any]] = collect_evidence) -> dict[str, Any]:
    """The ranked list with what it was computed from. No model takes part."""
    inputs = local_inputs(store, project_id)
    goals = {row["goal_id"]: row for row in inputs["goals"] if row["kind"] == "goal"}
    found = [_candidate(f"item:{row['item_id']}", "roadmap", row, origin=row["roadmap"], section=row["section"])
             for row in inputs["items"] if row["status"] not in ("done", "dropped")]
    found += [_candidate(f"request:{row['request_id']}", "request", row | {"status": "todo"}, origin="Request", section="")
              for row in inputs["requests"] if row["status"] == "open"]
    finished = {row["issue_key"] for row in inputs["jira"] if row["category"] == "done"}
    found = [row for row in found + _jira_candidates(inputs["jira"]) if row["jira_key"] not in finished]  # Jira knows best what is done
    coverage: dict[str, Any] = {"evidence": {"status": "ok"}, "jira": _jira_coverage(store, project_id)}
    try:
        pack = evidence(project_id)
        # Only the title and the score go on: the facts name the owner of a check-in.
        found += [_candidate(f"evidence:{row['id']}", "evidence", {"title": row["title"]}, origin=row["source"], section="",
                             evidence_score=float(row["score"]), evidence_count=1) for row in pack["items"][:MAX_EVIDENCE]]
        coverage["evidence"] |= {"count": len(pack["items"]), "unavailable": sorted(
            {str(row.get("reason") or name) for name, row in pack["coverage"].items() if row["status"] == "unavailable"})}
    except ModuleOff as exc:
        coverage["evidence"] = {"status": "off", "reason": str(exc)}
    except Exception as exc:  # noqa: BLE001 — a store that cannot be read never stops the ranking
        logger.warning("planning_evidence_unavailable project=%s error_type=%s", project_id, type(exc).__name__)
        coverage["evidence"] = {"status": "unavailable", "reason": "The problems DIA found could not be read."}
    links: dict[str, list[str]] = {}
    for candidate_id, goal_id in inputs["goal_links"]:
        links.setdefault(candidate_id, []).append(goal_id)
    for row in found:
        row["goal_ids"] = sorted({*row["goal_ids"], *links.get(row["id"], [])} & goals.keys())
    left_out = rejected(store.decisions(project_id))
    candidates = [row for row in merge(found, inputs["duplicates"]) if not left_out & {row["id"], *(other["id"] for other in row["merged"])}]
    for row in candidates:
        row["goals"] = [{key: goals[goal][key] for key in ("goal_id", "title", "importance")} for goal in row.pop("goal_ids")]
    jira = next(iter(store.rows("planning_jira", project_id)), None)
    allowed = set(json.loads(jira["project_keys_json"])) if jira else set()
    for row in candidates:
        ours = row["jira_key"] and row["jira_key"].rpartition("-")[0] in allowed
        row["jira_url"] = f"{jira['base_url']}/browse/{row['jira_key']}" if ours else None
    rows = priority.rank(candidates, today)
    days = capacity_days(inputs["capacity"], today)
    priority.fit(rows, days)
    return {"as_of": today.isoformat(), "priority_version": priority.PRIORITY_VERSION, "horizon_days": HORIZON_DAYS,
            "capacity_days": days, "rows": rows[:MAX_ROWS], "total": len(rows), "rejected": len(left_out),
            "coverage": coverage, "inputs_hash": inputs_hash(inputs)}
