"""Improvement plans, their tasks, evidence, metric snapshots and links
(.archcore/check-in-calendar/check-in-improvement-plan.spec.md).

One plan per project is current; regenerating adds a version. A task's ``task_id`` belongs to one version; its
``lineage_id`` carries over to the task that takes its place in the next version, so outside links (a Jira issue,
later) keep pointing at the same work. People move tasks between proposed, accepted, in progress and dropped;
only the evidence closes a task (``done``) and only the evidence reopens it.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from checkins.store import now_iso, parse_time

TASK_STATUSES = ("proposed", "accepted", "in_progress", "done", "dropped")
_MOVES = {"proposed": {"accepted", "dropped"}, "accepted": {"in_progress", "dropped"},
          "in_progress": {"accepted", "dropped"}, "dropped": {"proposed"}, "done": set()}
EVIDENCE_STATES = ("present", "resolved", "accepted", "dismissed", "unknown")
CLOSING_STATES = frozenset({"resolved", "accepted", "dismissed"})
OUTCOMES = ("pending", "improved", "unchanged", "regressed", "not_measurable")
CARRY_OVER_JACCARD = 0.5
REFRESH_DAYS = 7
LINK_SYSTEMS = ("jira", "linear", "github")


class InvalidTaskMove(ValueError):
    def __init__(self, current: str, target: str):
        super().__init__(f"A plan task cannot move from {current} to {target}."
                         + (" Only its evidence closes a task." if target == "done" else ""))


class PlanStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS improvement_plans (
                plan_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, version INTEGER NOT NULL, current INTEGER NOT NULL,
                period_json TEXT NOT NULL, result_json TEXT NOT NULL, coverage_json TEXT NOT NULL,
                priority_version INTEGER NOT NULL, model TEXT NOT NULL, provider TEXT NOT NULL, created_by TEXT NOT NULL,
                trigger TEXT NOT NULL, created_at TEXT NOT NULL, checked_at TEXT, UNIQUE (project_id, version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS improvement_plan_tasks (
                task_id TEXT PRIMARY KEY, lineage_id TEXT NOT NULL, plan_id TEXT NOT NULL, position INTEGER NOT NULL,
                band TEXT NOT NULL, score REAL NOT NULL, title TEXT NOT NULL, why TEXT NOT NULL, steps_json TEXT NOT NULL,
                evidence_ids_json TEXT NOT NULL, suggested_owner TEXT, owner_sub TEXT, effort TEXT NOT NULL,
                expected_outcome TEXT NOT NULL, metric TEXT NOT NULL, origin TEXT NOT NULL, status TEXT NOT NULL,
                auto_closed INTEGER NOT NULL DEFAULT 0, status_by TEXT, status_at TEXT NOT NULL, done_at TEXT,
                observed_until TEXT, outcome TEXT, outcome_before_json TEXT, outcome_after_json TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS improvement_plan_tasks_plan ON improvement_plan_tasks(plan_id, position)")
            db.execute("""CREATE TABLE IF NOT EXISTS improvement_plan_evidence (
                plan_id TEXT NOT NULL, evidence_id TEXT NOT NULL, source TEXT NOT NULL, title TEXT NOT NULL,
                severity TEXT NOT NULL, score REAL NOT NULL, baseline_json TEXT NOT NULL, state TEXT NOT NULL,
                checked_at TEXT, PRIMARY KEY (plan_id, evidence_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS improvement_plan_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT, plan_id TEXT NOT NULL, kind TEXT NOT NULL, taken_at TEXT NOT NULL,
                window_json TEXT NOT NULL, metrics_json TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS improvement_plan_activity (
                id INTEGER PRIMARY KEY AUTOINCREMENT, plan_id TEXT NOT NULL, task_id TEXT, actor TEXT NOT NULL,
                action TEXT NOT NULL, note TEXT, created_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS improvement_plan_settings (
                project_id TEXT PRIMARY KEY, weekly_refresh INTEGER NOT NULL, auto_regenerate INTEGER NOT NULL,
                updated_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS improvement_plan_links (
                lineage_id TEXT NOT NULL, system TEXT NOT NULL, external_key TEXT NOT NULL, url TEXT,
                created_at TEXT NOT NULL, PRIMARY KEY (lineage_id, system))""")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _log(db: sqlite3.Connection, plan_id: str, actor: str, action: str, *, task_id: str | None = None,
             note: str | None = None) -> None:
        db.execute("INSERT INTO improvement_plan_activity (plan_id, task_id, actor, action, note, created_at) "
                   "VALUES (?, ?, ?, ?, ?, ?)", (plan_id, task_id, actor, action, note, now_iso()))

    # ---- writing a plan -------------------------------------------------------------------------------------------------

    def save_plan(self, project_id: str, result: dict[str, Any], pack: dict[str, Any], period: dict[str, str], *,
                  model: str, provider: str, created_by: str, trigger: str, priority_version: int,
                  baseline: dict[str, Any], window: dict[str, str], created_at: str | None = None) -> dict[str, Any]:
        """Store a new current version with its tasks, evidence copies and baseline snapshot, carrying over tasks."""
        plan_id, now = "ipn_" + uuid4().hex, created_at or now_iso()
        items = {item["id"]: item for item in pack["items"]}
        cited = {ref for task in result["tasks"] for ref in task["evidence_ids"]}
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT plan_id FROM improvement_plans WHERE project_id=? AND current=1",
                                  (project_id,)).fetchone()
            old_tasks = ([dict(row) for row in db.execute(
                "SELECT * FROM improvement_plan_tasks WHERE plan_id=? AND status IN ('accepted','in_progress')",
                (previous["plan_id"],))] if previous else [])
            version = db.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM improvement_plans WHERE project_id=?",
                                 (project_id,)).fetchone()[0]
            db.execute("UPDATE improvement_plans SET current=0 WHERE project_id=?", (project_id,))
            summary = {key: result[key] for key in ("label", "summary", "themes", "risks")}
            db.execute("INSERT INTO improvement_plans (plan_id, project_id, version, current, period_json, result_json, "
                       "coverage_json, priority_version, model, provider, created_by, trigger, created_at, checked_at) "
                       "VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (plan_id, project_id, version, json.dumps(period), json.dumps(summary),
                        json.dumps(pack["coverage"]), priority_version, model[:200], provider[:32], created_by[:255],
                        trigger, now, now))
            taken: set[str] = set()
            for task in result["tasks"]:
                carried = _carry_over(task["evidence_ids"], old_tasks, taken)
                task_id = "ipt_" + uuid4().hex
                lineage = carried["lineage_id"] if carried else "ipl_" + uuid4().hex
                db.execute("""INSERT INTO improvement_plan_tasks (task_id, lineage_id, plan_id, position, band, score,
                    title, why, steps_json, evidence_ids_json, suggested_owner, owner_sub, effort, expected_outcome,
                    metric, origin, status, status_by, status_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?)""",
                           (task_id, lineage, plan_id, task["position"], task["band"], task["score"], task["title"],
                            task["why"], json.dumps(task["steps"]), json.dumps(task["evidence_ids"]),
                            task["suggested_owner"], carried["owner_sub"] if carried else None, task["effort"],
                            task["expected_outcome"], task["metric"], task["origin"],
                            carried["status"] if carried else "proposed", created_by[:255], now))
                if carried:
                    self._log(db, plan_id, "system", "carried_over", task_id=task_id, note=carried["task_id"])
            for ref in cited:
                item = items[ref]
                db.execute("INSERT INTO improvement_plan_evidence (plan_id, evidence_id, source, title, severity, score, "
                           "baseline_json, state, checked_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'present', ?)",
                           (plan_id, ref, item["source"], item["title"], item["severity"], item["score"],
                            json.dumps({"facts": item["facts"], "observed_at": item.get("observed_at")}), now))
            db.execute("INSERT INTO improvement_plan_snapshots (plan_id, kind, taken_at, window_json, metrics_json) "
                       "VALUES (?, 'baseline', ?, ?, ?)", (plan_id, now, json.dumps(window), json.dumps(baseline)))
            self._log(db, plan_id, created_by[:255], "generated", note=trigger)
        return self.plan(plan_id)

    # ---- reading ----------------------------------------------------------------------------------------------------

    @staticmethod
    def _plan_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["current"] = bool(item["current"])
        item["period"] = json.loads(item.pop("period_json"))
        item["coverage"] = json.loads(item.pop("coverage_json"))
        item.update(json.loads(item.pop("result_json")))
        return item

    @staticmethod
    def _task_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["steps"] = json.loads(item.pop("steps_json"))
        item["evidence_ids"] = json.loads(item.pop("evidence_ids_json"))
        item["auto_closed"] = bool(item["auto_closed"])
        for key in ("outcome_before", "outcome_after"):
            raw = item.pop(f"{key}_json")
            item[key] = json.loads(raw) if raw else None
        return item

    def plan(self, plan_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM improvement_plans WHERE plan_id=?", (plan_id,)).fetchone()
        if row is None:
            raise KeyError(plan_id)
        return self._plan_row(row)

    def current(self, project_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM improvement_plans WHERE project_id=? AND current=1", (project_id,)).fetchone()
        return self._plan_row(row) if row else None

    def history(self, project_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM improvement_plans WHERE project_id=? ORDER BY version DESC LIMIT 50",
                              (project_id,)).fetchall()
        return [self._plan_row(row) for row in rows]

    def tasks(self, plan_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM improvement_plan_tasks WHERE plan_id=? ORDER BY position",
                              (plan_id,)).fetchall()
            links = self._links(db, [row["lineage_id"] for row in rows])
        return [{**self._task_row(row), "links": links.get(row["lineage_id"], [])} for row in rows]

    def task(self, project_id: str, task_id: str) -> dict[str, Any]:
        """A task of the project's plans; KeyError when it belongs to no plan of the project."""
        with self._connect() as db:
            row = db.execute("SELECT t.* FROM improvement_plan_tasks t JOIN improvement_plans p ON p.plan_id=t.plan_id "
                             "WHERE t.task_id=? AND p.project_id=?", (task_id, project_id)).fetchone()
        if row is None:
            raise KeyError(task_id)
        return self._task_row(row)

    def evidence(self, plan_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM improvement_plan_evidence WHERE plan_id=? ORDER BY score DESC, evidence_id",
                              (plan_id,)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["baseline"] = json.loads(item.pop("baseline_json"))
            result.append(item)
        return result

    def snapshots(self, plan_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT kind, taken_at, window_json, metrics_json FROM improvement_plan_snapshots "
                              "WHERE plan_id=? ORDER BY id", (plan_id,)).fetchall()
        return [{"kind": row["kind"], "taken_at": row["taken_at"], "window": json.loads(row["window_json"]),
                 "metrics": json.loads(row["metrics_json"])} for row in rows]

    def activity(self, plan_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT task_id, actor, action, note, created_at FROM improvement_plan_activity "
                              "WHERE plan_id=? ORDER BY id", (plan_id,)).fetchall()
        return [dict(row) for row in rows]

    # ---- people's moves ---------------------------------------------------------------------------------------------

    def move_task(self, project_id: str, task_id: str, target: str, *, actor: str) -> dict[str, Any]:
        if target not in TASK_STATUSES:
            raise ValueError(f"Unknown plan task status: {target}.")
        task = self.task(project_id, task_id)
        if target not in _MOVES[task["status"]]:
            raise InvalidTaskMove(task["status"], target)
        with self._connect() as db:
            db.execute("UPDATE improvement_plan_tasks SET status=?, status_by=?, status_at=? WHERE task_id=?",
                       (target, actor, now_iso(), task_id))
            self._log(db, task["plan_id"], actor, "task_status", task_id=task_id, note=f"{task['status']}->{target}")
        return self.task(project_id, task_id)

    def assign_task(self, project_id: str, task_id: str, owner_sub: str | None, *, actor: str) -> dict[str, Any]:
        task = self.task(project_id, task_id)
        with self._connect() as db:
            db.execute("UPDATE improvement_plan_tasks SET owner_sub=? WHERE task_id=?", (owner_sub or None, task_id))
            self._log(db, task["plan_id"], actor, "assigned", task_id=task_id, note=owner_sub or None)
        return self.task(project_id, task_id)

    # ---- the resolver's writes (plan_progress) -------------------------------------------------------------------------

    def set_evidence_states(self, plan_id: str, states: dict[str, str]) -> None:
        now = now_iso()
        with self._connect() as db:
            db.executemany("UPDATE improvement_plan_evidence SET state=?, checked_at=? WHERE plan_id=? AND evidence_id=?",
                           [(state, now, plan_id, ref) for ref, state in states.items() if state in EVIDENCE_STATES])
            db.execute("UPDATE improvement_plans SET checked_at=? WHERE plan_id=?", (now, plan_id))

    def close_task(self, task_id: str, *, done_at: str, observed_until: str, before: dict[str, Any]) -> None:
        with self._connect() as db:
            row = db.execute("SELECT plan_id FROM improvement_plan_tasks WHERE task_id=?", (task_id,)).fetchone()
            db.execute("UPDATE improvement_plan_tasks SET status='done', auto_closed=1, status_by='evidence', "
                       "status_at=?, done_at=?, observed_until=?, outcome='pending', outcome_before_json=?, "
                       "outcome_after_json=NULL WHERE task_id=?",
                       (done_at, done_at, observed_until, json.dumps(before), task_id))
            self._log(db, row["plan_id"], "evidence", "auto_closed", task_id=task_id)

    def reopen_task(self, task_id: str, *, note: str) -> None:
        with self._connect() as db:
            row = db.execute("SELECT plan_id FROM improvement_plan_tasks WHERE task_id=?", (task_id,)).fetchone()
            db.execute("UPDATE improvement_plan_tasks SET status='in_progress', auto_closed=0, status_by='evidence', "
                       "status_at=?, done_at=NULL, observed_until=NULL WHERE task_id=?", (now_iso(), task_id))
            self._log(db, row["plan_id"], "evidence", "reopened", task_id=task_id, note=note)

    def set_outcome(self, task_id: str, outcome: str, after: dict[str, Any] | None) -> None:
        if outcome not in OUTCOMES:
            raise ValueError(f"Unknown outcome: {outcome}.")
        with self._connect() as db:
            db.execute("UPDATE improvement_plan_tasks SET outcome=?, outcome_after_json=? WHERE task_id=?",
                       (outcome, json.dumps(after) if after is not None else None, task_id))

    def add_snapshot(self, plan_id: str, metrics: dict[str, Any], window: dict[str, str], *, kind: str = "refresh") -> None:
        with self._connect() as db:
            db.execute("INSERT INTO improvement_plan_snapshots (plan_id, kind, taken_at, window_json, metrics_json) "
                       "VALUES (?, ?, ?, ?, ?)", (plan_id, kind, now_iso(), json.dumps(window), json.dumps(metrics)))
            self._log(db, plan_id, "system", "refreshed")

    def due_for_refresh(self, now: datetime | None = None) -> list[dict[str, Any]]:
        """Current plans with weekly refresh on whose newest snapshot is a week old or older."""
        cutoff = ((now or datetime.now(timezone.utc)) - timedelta(days=REFRESH_DAYS)).isoformat()
        with self._connect() as db:
            rows = db.execute("""SELECT p.* FROM improvement_plans p
                LEFT JOIN improvement_plan_settings s ON s.project_id=p.project_id
                WHERE p.current=1 AND COALESCE(s.weekly_refresh, 1)=1
                AND (SELECT MAX(taken_at) FROM improvement_plan_snapshots n WHERE n.plan_id=p.plan_id) <= ?""",
                              (cutoff,)).fetchall()
        return [self._plan_row(row) for row in rows]

    # ---- settings and links ------------------------------------------------------------------------------------------

    def settings(self, project_id: str) -> dict[str, bool]:
        with self._connect() as db:
            row = db.execute("SELECT weekly_refresh, auto_regenerate FROM improvement_plan_settings WHERE project_id=?",
                             (project_id,)).fetchone()
        return {"weekly_refresh": bool(row["weekly_refresh"]) if row else True,
                "auto_regenerate": bool(row["auto_regenerate"]) if row else False}

    def save_settings(self, project_id: str, *, weekly_refresh: bool, auto_regenerate: bool) -> dict[str, bool]:
        with self._connect() as db:
            db.execute("INSERT INTO improvement_plan_settings (project_id, weekly_refresh, auto_regenerate, updated_at) "
                       "VALUES (?, ?, ?, ?) ON CONFLICT(project_id) DO UPDATE SET weekly_refresh=excluded.weekly_refresh, "
                       "auto_regenerate=excluded.auto_regenerate, updated_at=excluded.updated_at",
                       (project_id, int(weekly_refresh), int(auto_regenerate), now_iso()))
        return self.settings(project_id)

    def add_link(self, lineage_id: str, system: str, external_key: str, url: str | None = None) -> None:
        """Record the outside item a task lineage maps to (for the later tracker sync; spec 7b)."""
        if system not in LINK_SYSTEMS:
            raise ValueError(f"Unknown link system: {system}.")
        with self._connect() as db:
            db.execute("INSERT OR REPLACE INTO improvement_plan_links (lineage_id, system, external_key, url, created_at) "
                       "VALUES (?, ?, ?, ?, ?)", (lineage_id, system, external_key[:128], url, now_iso()))

    @staticmethod
    def _links(db: sqlite3.Connection, lineage_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        if not lineage_ids:
            return {}
        marks = ",".join("?" for _ in lineage_ids)
        rows = db.execute(f"SELECT lineage_id, system, external_key, url FROM improvement_plan_links "
                          f"WHERE lineage_id IN ({marks}) ORDER BY system", lineage_ids).fetchall()
        links: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            links.setdefault(row["lineage_id"], []).append(
                {"system": row["system"], "external_key": row["external_key"], "url": row["url"]})
        return links


def _carry_over(evidence_ids: list[str], old_tasks: list[dict[str, Any]], taken: set[str]) -> dict[str, Any] | None:
    """The accepted or in-progress task of the previous version this task continues, if their evidence overlaps."""
    new = set(evidence_ids)
    best, best_overlap = None, 0.0
    for old in old_tasks:
        if old["task_id"] in taken:
            continue
        previous = set(json.loads(old["evidence_ids_json"]))
        overlap = len(new & previous) / len(new | previous) if new | previous else 0.0
        if overlap >= CARRY_OVER_JACCARD and overlap > best_overlap:
            best, best_overlap = old, overlap
    if best is not None:
        taken.add(best["task_id"])
    return best


def checked_recently(plan: dict[str, Any], minutes: int = 15, now: datetime | None = None) -> bool:
    if not plan.get("checked_at"):
        return False
    return (now or datetime.now(timezone.utc)) - parse_time(plan["checked_at"]) < timedelta(minutes=minutes)
