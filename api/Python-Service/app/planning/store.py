"""SQLite store of Planning (.archcore/planning/planning.spec.md, Surface): roadmaps, goals, requests, capacity,
recommendations and decisions.

One file, ``planning.sqlite``, in the snapshot root. Every table holds ``project_id``, so deleting a project in Data
management removes its rows.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator
from uuid import uuid4

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS planning_settings (
        project_id TEXT PRIMARY KEY, model_consent INTEGER NOT NULL DEFAULT 0, updated_by TEXT, updated_at TEXT,
        velocity_enabled INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS planning_roadmaps (
        roadmap_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, name TEXT NOT NULL, filename TEXT NOT NULL,
        version INTEGER NOT NULL, layout_json TEXT NOT NULL DEFAULT '{}', imported_by TEXT NOT NULL,
        imported_at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS planning_roadmaps_project ON planning_roadmaps(project_id)",
    """CREATE TABLE IF NOT EXISTS planning_items (
        item_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, roadmap_id TEXT NOT NULL, item_key TEXT NOT NULL,
        title TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, owner TEXT NOT NULL DEFAULT '',
        goal_id TEXT, start_on TEXT, due_on TEXT, size TEXT, priority TEXT, jira_key TEXT,
        reference TEXT NOT NULL DEFAULT '', section TEXT NOT NULL DEFAULT '', position INTEGER NOT NULL,
        updated_at TEXT NOT NULL, UNIQUE (roadmap_id, item_key))""",
    "CREATE INDEX IF NOT EXISTS planning_items_project ON planning_items(project_id)",
    """CREATE TABLE IF NOT EXISTS planning_goals (
        goal_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '', importance TEXT NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS planning_goals_project ON planning_goals(project_id)",
    """CREATE TABLE IF NOT EXISTS planning_requests (
        request_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, title TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL, goal_id TEXT, due_on TEXT, size TEXT, priority TEXT, jira_key TEXT,
        created_by TEXT NOT NULL, created_at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS planning_requests_project ON planning_requests(project_id)",
    """CREATE TABLE IF NOT EXISTS planning_capacity (
        capacity_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, label TEXT NOT NULL, days REAL NOT NULL,
        starts_on TEXT NOT NULL, ends_on TEXT NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS planning_capacity_project ON planning_capacity(project_id)",
    """CREATE TABLE IF NOT EXISTS planning_recommendations (
        recommendation_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, version INTEGER NOT NULL, ranking_json TEXT NOT NULL,
        inputs_hash TEXT NOT NULL, narrative_json TEXT, model TEXT, model_note TEXT, created_by TEXT NOT NULL,
        created_at TEXT NOT NULL, UNIQUE (project_id, version))""",
    # What the model proposed. It counts only once a person confirms it (clause 11).
    """CREATE TABLE IF NOT EXISTS planning_suggestions (
        suggestion_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, kind TEXT NOT NULL, candidate_id TEXT NOT NULL,
        target_id TEXT NOT NULL, why TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, decided_by TEXT, decided_at TEXT,
        created_at TEXT NOT NULL, UNIQUE (project_id, kind, candidate_id, target_id))""",
    """CREATE TABLE IF NOT EXISTS planning_decisions (
        decision_id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, recommendation_id TEXT NOT NULL,
        candidate_id TEXT NOT NULL, title TEXT NOT NULL, action TEXT NOT NULL, before_id TEXT, reason TEXT NOT NULL,
        actor TEXT NOT NULL, at TEXT NOT NULL, inputs_hash TEXT NOT NULL, row_json TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS planning_decisions_project ON planning_decisions(project_id, decision_id)",
    # Jira (planning/jira). The token is encrypted; ``fields_json`` holds the ids of the points and epic fields.
    """CREATE TABLE IF NOT EXISTS planning_jira (
        project_id TEXT PRIMARY KEY, base_url TEXT NOT NULL, username TEXT NOT NULL DEFAULT '', token_enc TEXT NOT NULL,
        project_keys_json TEXT NOT NULL, fields_json TEXT NOT NULL DEFAULT '{"epic": null, "points": null}',
        statuses_json TEXT NOT NULL DEFAULT '{}', last_sync_at TEXT, last_full_at TEXT, last_try_at TEXT,
        last_error TEXT, paused INTEGER NOT NULL DEFAULT 0,
        left_out INTEGER NOT NULL DEFAULT 0, updated_by TEXT NOT NULL, updated_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS planning_jira_links (
        link_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL, label TEXT NOT NULL,
        jql TEXT NOT NULL, board_id TEXT, url TEXT NOT NULL, error TEXT, created_by TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE (project_id, kind, ref))""",
    """CREATE TABLE IF NOT EXISTS planning_jira_issues (
        project_id TEXT NOT NULL, issue_key TEXT NOT NULL, title TEXT NOT NULL, type TEXT NOT NULL, status_id TEXT NOT NULL,
        status TEXT NOT NULL, category TEXT NOT NULL, priority TEXT, assignee TEXT, points REAL, epic_key TEXT,
        components_json TEXT NOT NULL, labels_json TEXT NOT NULL, created_at TEXT, updated_at TEXT, resolved_at TEXT, due_on TEXT,
        blocked_by_json TEXT NOT NULL, blocks_json TEXT NOT NULL, history_json TEXT NOT NULL, link_ids_json TEXT NOT NULL,
        seen_at TEXT NOT NULL, PRIMARY KEY (project_id, issue_key))""",
    """CREATE TABLE IF NOT EXISTS planning_jira_sprints (
        project_id TEXT NOT NULL, board_id TEXT NOT NULL, sprint_id TEXT NOT NULL, name TEXT NOT NULL, state TEXT NOT NULL,
        start_at TEXT, end_at TEXT, PRIMARY KEY (project_id, board_id, sprint_id))""",
    # The team (planning/team.py). Jira supplies name, key and e-mail; an operator decides who belongs. ``subject`` is the
    # DIA account an operator confirmed; ``claim_*`` is a member saying "this is me", which counts only once confirmed.
    """CREATE TABLE IF NOT EXISTS planning_people (
        person_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, jira_name TEXT NOT NULL, jira_key TEXT, display TEXT NOT NULL,
        email TEXT, status TEXT NOT NULL DEFAULT 'suggested', area TEXT NOT NULL DEFAULT '', availability INTEGER NOT NULL DEFAULT 100,
        subject TEXT, claim_subject TEXT, claim_label TEXT, git_username TEXT, updated_by TEXT, updated_at TEXT NOT NULL, UNIQUE (project_id, jira_name))""",
    # Jira shows every change under the shared account, so this is where DIA records who confirmed one.
    """CREATE TABLE IF NOT EXISTS planning_assignments (
        assignment_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, issue_key TEXT NOT NULL, jira_name TEXT NOT NULL, display TEXT NOT NULL,
        state TEXT NOT NULL, note TEXT NOT NULL, via TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS planning_assignments_project ON planning_assignments(project_id, at)",
    # GitLab repositories whose merges lead to a next task (planning/gitlab.py). The token is read from the Git source of
    # ``source_project_id``, or is the encrypted one here.
    """CREATE TABLE IF NOT EXISTS planning_repositories (
        repository_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, repository TEXT NOT NULL, url TEXT NOT NULL,
        source_project_id TEXT, token_enc TEXT, since TEXT NOT NULL, last_checked_at TEXT, last_try_at TEXT, last_error TEXT,
        created_by TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE (project_id, repository))""",
    """CREATE TABLE IF NOT EXISTS planning_merges (
        merge_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, repository_id TEXT NOT NULL, iid INTEGER NOT NULL, title TEXT NOT NULL,
        url TEXT NOT NULL, author TEXT NOT NULL, author_username TEXT NOT NULL, merged_at TEXT NOT NULL, issue_keys_json TEXT NOT NULL,
        person_id TEXT, state TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE (project_id, repository_id, iid))""",
    # ``held`` is the one open suggestion of a person; it keeps the task from others until ``held_until``.
    """CREATE TABLE IF NOT EXISTS planning_next_tasks (
        next_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, person_id TEXT NOT NULL, merge_id TEXT, issue_key TEXT NOT NULL,
        options_json TEXT NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', held_until TEXT NOT NULL,
        created_at TEXT NOT NULL, decided_by TEXT, decided_at TEXT)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS planning_next_tasks_open ON planning_next_tasks(project_id, person_id) WHERE state='held'",
)
_ADDED_COLUMNS = (("planning_settings", "velocity_enabled", "INTEGER NOT NULL DEFAULT 0"),)
TABLES = ("planning_settings", "planning_roadmaps", "planning_items", "planning_goals", "planning_requests",
          "planning_capacity", "planning_recommendations", "planning_suggestions", "planning_decisions",
          "planning_jira", "planning_jira_links", "planning_jira_issues", "planning_jira_sprints",
          "planning_people", "planning_assignments", "planning_repositories", "planning_merges", "planning_next_tasks")
KEPT_RECOMMENDATIONS = 50


class Conflict(ValueError):
    """The stored rows changed in between; the message says what to do."""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


class ProjectStore:
    """A SQLite file whose tables all hold ``project_id``."""

    def __init__(self, path: Path | str, schema: tuple[str, ...], added_columns: tuple[tuple[str, str, str], ...] = ()):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            for statement in schema:
                db.execute(statement)
            for table, column, kind in added_columns:  # a file made by an earlier version
                if column not in {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """One transaction: committed on success, always closed."""
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
        finally:
            db.close()

    # ---- rows of one table, always within one project ----------------------------------------------------------------

    def rows(self, table: str, project_id: str, order: str = "rowid") -> list[dict[str, Any]]:
        with self.connect() as db:
            return [dict(row) for row in db.execute(f"SELECT * FROM {table} WHERE project_id=? ORDER BY {order}", (project_id,))]

    def insert(self, table: str, row: dict[str, Any]) -> dict[str, Any]:
        with self.connect() as db:
            insert(db, table, row)
        return row

    def update(self, table: str, id_column: str, project_id: str, row_id: str, change: dict[str, Any]) -> dict[str, Any]:
        """Raises KeyError when the project has no such row."""
        with self.connect() as db:
            if change:
                db.execute(f"UPDATE {table} SET {', '.join(f'{name}=?' for name in change)} WHERE project_id=? AND {id_column}=?",
                           (*change.values(), project_id, row_id))
            row = db.execute(f"SELECT * FROM {table} WHERE project_id=? AND {id_column}=?", (project_id, row_id)).fetchone()
        if row is None:
            raise KeyError(row_id)
        return dict(row)

    def delete(self, table: str, id_column: str, project_id: str, row_id: str) -> None:
        with self.connect() as db:
            if not db.execute(f"DELETE FROM {table} WHERE project_id=? AND {id_column}=?", (project_id, row_id)).rowcount:
                raise KeyError(row_id)


class PlanningStore(ProjectStore):
    def __init__(self, path: Path | str | None = None):
        if path is None:
            from data_admin.paths import sqlite_files

            path = sqlite_files()["planning"]
        super().__init__(path, _SCHEMA, _ADDED_COLUMNS)

    # ---- settings ----------------------------------------------------------------------------------------------------

    def _switch(self, project_id: str, name: str) -> bool:
        row = next(iter(self.rows("planning_settings", project_id)), None)
        return bool(row and row[name])

    def _set_switch(self, project_id: str, name: str, on: bool, actor: str) -> None:
        with self.connect() as db:
            db.execute(f"INSERT INTO planning_settings(project_id, {name}, updated_by, updated_at) VALUES(?, ?, ?, ?) "
                       f"ON CONFLICT(project_id) DO UPDATE SET {name}=excluded.{name}, "
                       "updated_by=excluded.updated_by, updated_at=excluded.updated_at", (project_id, int(on), actor, now_iso()))

    def model_consent(self, project_id: str) -> bool:
        return self._switch(project_id, "model_consent")

    def set_model_consent(self, project_id: str, allowed: bool, *, actor: str) -> None:
        self._set_switch(project_id, "model_consent", allowed, actor)

    def velocity_enabled(self, project_id: str) -> bool:
        return self._switch(project_id, "velocity_enabled")

    def set_velocity_enabled(self, project_id: str, on: bool, *, actor: str) -> None:
        self._set_switch(project_id, "velocity_enabled", on, actor)

    # ---- recommendations and decisions -------------------------------------------------------------------------------

    def save_recommendation(self, project_id: str, ranking: dict[str, Any], *, narrative: dict[str, Any] | None,
                            model: str | None, model_note: str | None, suggestions: list[dict[str, str]],
                            created_by: str) -> str:
        recommendation_id, now = new_id("prc"), now_iso()
        with self.connect() as db:
            version = db.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM planning_recommendations WHERE project_id=?",
                                 (project_id,)).fetchone()[0]
            insert(db, "planning_recommendations", {
                "recommendation_id": recommendation_id, "project_id": project_id, "version": version,
                "ranking_json": json.dumps(ranking), "inputs_hash": ranking["inputs_hash"],
                "narrative_json": json.dumps(narrative) if narrative else None, "model": model, "model_note": model_note,
                "created_by": created_by, "created_at": now})
            for row in suggestions:  # one a person already decided stays decided
                db.execute("INSERT OR IGNORE INTO planning_suggestions(suggestion_id, project_id, kind, candidate_id, target_id, "
                           "why, status, created_at) VALUES(?, ?, ?, ?, ?, ?, 'suggested', ?)",
                           (new_id("psg"), project_id, row["kind"], row["candidate_id"], row["target_id"], row["why"], now))
            # A version that a decision points to is part of the record and stays.
            db.execute("DELETE FROM planning_recommendations WHERE project_id=? AND version<=? AND recommendation_id NOT IN "
                       "(SELECT recommendation_id FROM planning_decisions WHERE project_id=?)",
                       (project_id, version - KEPT_RECOMMENDATIONS, project_id))
        return recommendation_id

    def recommendation(self, project_id: str, recommendation_id: str | None = None) -> dict[str, Any] | None:
        """This recommendation, or the newest one."""
        with self.connect() as db:
            row = db.execute("SELECT * FROM planning_recommendations WHERE project_id=? AND (? IS NULL OR recommendation_id=?) "
                             "ORDER BY version DESC LIMIT 1", (project_id, recommendation_id, recommendation_id)).fetchone()
        if row is None:
            return None
        found = dict(row)
        return found | {"ranking": json.loads(found.pop("ranking_json")), "narrative": json.loads(found.pop("narrative_json") or "null")}

    def add_decision(self, row: dict[str, Any]) -> None:
        """Only on the newest recommendation: a decision on an older list would rest on inputs nobody looked at."""
        with self.connect() as db:
            newest = db.execute("SELECT recommendation_id FROM planning_recommendations WHERE project_id=? ORDER BY version DESC LIMIT 1",
                                (row["project_id"],)).fetchone()
            if newest is None or newest["recommendation_id"] != row["recommendation_id"]:
                raise Conflict("Someone made a newer recommendation. Reload the page, then decide on that one.")
            insert(db, "planning_decisions", row)

    def decisions(self, project_id: str, limit: int = 100_000) -> list[dict[str, Any]]:
        """Newest first."""
        with self.connect() as db:
            rows = db.execute("SELECT d.*, r.version FROM planning_decisions d LEFT JOIN planning_recommendations r "
                              "USING (recommendation_id) WHERE d.project_id=? ORDER BY d.decision_id DESC LIMIT ?", (project_id, limit)).fetchall()
        return [{key: value for key, value in dict(row).items() if key != "row_json"} | {"row": json.loads(row["row_json"])} for row in rows]


def insert(db: sqlite3.Connection, table: str, row: dict[str, Any]) -> None:
    db.execute(f"INSERT INTO {table}({', '.join(row)}) VALUES({', '.join('?' * len(row))})", tuple(row.values()))
