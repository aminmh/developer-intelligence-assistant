"""SQLite store of Developer measures (.archcore/planning/developer-measures.spec.md, Surface): facts about commits and
merge requests of the people on the team list, decisions about bugs, exclusions and the log of who looked.

Figures are never stored: ``report.py`` computes them from these facts when an admin asks. No text of a comment is kept.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

from planning.store import ProjectStore, new_id, now_iso

KEPT_DAYS = 180
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS measure_settings (
        project_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0, review_json TEXT NOT NULL DEFAULT '[]',
        rejected_json TEXT NOT NULL DEFAULT '[]', bug_types_json TEXT NOT NULL DEFAULT '[]', updated_by TEXT NOT NULL, updated_at TEXT NOT NULL,
        last_round_at TEXT)""",
    # One row per place DIA reads: ``git:<project>`` or ``gitlab:<repository id>``. ``cursor`` is what was read last,
    # ``people`` the team list it was read for.
    """CREATE TABLE IF NOT EXISTS measure_sources (
        project_id TEXT NOT NULL, source TEXT NOT NULL, label TEXT NOT NULL, cursor TEXT, people TEXT, since TEXT, last_done_at TEXT,
        last_error TEXT, PRIMARY KEY (project_id, source))""",
    # ``origins_json``: earlier commit -> number of its lines that this commit changed. ``person_id`` is NULL for a commit
    # by someone else that names a Jira issue: it can be the fix of a bug. ``email`` is kept for people on the team only, so
    # that a corrected author also moves the commits that left the history DIA holds.
    """CREATE TABLE IF NOT EXISTS measure_commits (
        project_id TEXT NOT NULL, repository TEXT NOT NULL, sha TEXT NOT NULL, person_id TEXT, at TEXT NOT NULL, subject TEXT NOT NULL,
        keys_json TEXT NOT NULL, added INTEGER NOT NULL, bulk INTEGER NOT NULL, agent INTEGER, origins_json TEXT NOT NULL, email TEXT,
        PRIMARY KEY (project_id, repository, sha))""",
    # Commit authors that matched nobody, and what an admin chose for them.
    """CREATE TABLE IF NOT EXISTS measure_authors (
        project_id TEXT NOT NULL, email TEXT NOT NULL, name TEXT NOT NULL, commits INTEGER NOT NULL, state TEXT NOT NULL, person_id TEXT,
        seen_at TEXT NOT NULL, PRIMARY KEY (project_id, email))""",
    # ``given_json``: person -> number of comments they wrote on this merge request of someone else.
    """CREATE TABLE IF NOT EXISTS measure_merges (
        project_id TEXT NOT NULL, repository_id TEXT NOT NULL, iid INTEGER NOT NULL, person_id TEXT, title TEXT NOT NULL, url TEXT NOT NULL,
        merged_at TEXT NOT NULL, lines INTEGER NOT NULL, comments INTEGER NOT NULL, threads INTEGER NOT NULL, given_json TEXT NOT NULL,
        PRIMARY KEY (project_id, repository_id, iid))""",
    """CREATE TABLE IF NOT EXISTS measure_bugs (
        project_id TEXT NOT NULL, issue_key TEXT NOT NULL, state TEXT NOT NULL, repository TEXT, sha TEXT, person_id TEXT, reason TEXT NOT NULL,
        decided_by TEXT NOT NULL, decided_at TEXT NOT NULL, PRIMARY KEY (project_id, issue_key))""",
    """CREATE TABLE IF NOT EXISTS measure_exclusions (
        exclusion_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, person_id TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL,
        reason TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL, UNIQUE (project_id, person_id, kind, ref))""",
    """CREATE TABLE IF NOT EXISTS measure_views (
        view_id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, actor TEXT NOT NULL, what TEXT NOT NULL, at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS measure_views_project ON measure_views(project_id, view_id)",
)
_AGES = (("measure_commits", "at"), ("measure_merges", "merged_at"), ("measure_bugs", "decided_at"), ("measure_exclusions", "at"), ("measure_authors", "seen_at"), ("measure_views", "at"))
_OFF = {"enabled": False, "review": [], "rejected": [], "bug_types": [], "updated_at": None}


def oldest(days: float = KEPT_DAYS) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")


class MeasuresStore(ProjectStore):
    def __init__(self, path: Path | str | None = None):
        if path is None:
            from data_admin.paths import sqlite_files

            path = sqlite_files()["measures"]
        super().__init__(path, _SCHEMA)

    def settings(self, project_id: str) -> dict[str, Any]:
        row = next(iter(self.rows("measure_settings", project_id)), None)
        return _OFF if row is None else {"enabled": bool(row["enabled"]), "updated_at": row["updated_at"],
                                         **{name: json.loads(row[f"{name}_json"]) for name in ("review", "rejected", "bug_types")}}

    def save_settings(self, project_id: str, wanted: dict[str, Any], *, actor: str) -> None:
        values = (int(wanted["enabled"]), *(json.dumps(sorted(set(wanted[name]))) for name in ("review", "rejected", "bug_types")), actor, now_iso())
        with self.connect() as db:
            db.execute("INSERT INTO measure_settings(project_id, enabled, review_json, rejected_json, bug_types_json, updated_by, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?) "
                       "ON CONFLICT(project_id) DO UPDATE SET enabled=excluded.enabled, review_json=excluded.review_json, rejected_json=excluded.rejected_json, "
                       "bug_types_json=excluded.bug_types_json, updated_by=excluded.updated_by, updated_at=excluded.updated_at", (project_id, *values))

    def due(self, before: str) -> list[str]:
        """The projects that measure and whose last round ended before ``before``, the one that waits longest first."""
        with self.connect() as db:
            return [row["project_id"] for row in db.execute("SELECT project_id FROM measure_settings WHERE enabled=1 AND COALESCE(last_round_at, '')<? ORDER BY COALESCE(last_round_at, ''), project_id", (before,))]

    def projects(self) -> list[str]:
        """Every project that ever measured, also while its switch is off."""
        with self.connect() as db:
            return [row["project_id"] for row in db.execute("SELECT project_id FROM measure_settings ORDER BY project_id")]

    def forget_old(self) -> None:
        """Delete what is older than 180 days in every project (clause 16)."""
        with self.connect() as db:
            for table, column in _AGES:
                db.execute(f"DELETE FROM {table} WHERE {column}<?", (oldest(),))

    def viewed(self, project_id: str, actor: str, what: str) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO measure_views(project_id, actor, what, at) VALUES(?, ?, ?, ?)", (project_id, actor, what, now_iso()))

    def exclude(self, project_id: str, person_id: str, kind: str, ref: str, reason: str, *, actor: str) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO measure_exclusions VALUES(?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(project_id, person_id, kind, ref) DO UPDATE SET reason=excluded.reason, "
                       "actor=excluded.actor, at=excluded.at", (new_id("exc"), project_id, person_id, kind, ref, reason, actor, now_iso()))

    def forget(self, project_id: str, member_ids: set[str]) -> None:
        """Delete what is older than 180 days and every fact about someone who left the team list (clause 17)."""
        self.forget_old()
        gone = f"person_id IS NOT NULL AND person_id NOT IN ({','.join('?' * len(member_ids))})"
        with self.connect() as db:
            for table in ("measure_commits", "measure_merges", "measure_bugs", "measure_exclusions", "measure_authors"):
                db.execute(f"DELETE FROM {table} WHERE project_id=? AND {gone}", (project_id, *member_ids))
            for row in db.execute("SELECT repository_id, iid, person_id, given_json FROM measure_merges WHERE project_id=?", (project_id,)).fetchall():
                given = json.loads(row["given_json"])
                kept = {person: count for person, count in given.items() if person in member_ids}
                if kept != given and (kept or row["person_id"]):
                    db.execute("UPDATE measure_merges SET given_json=? WHERE project_id=? AND repository_id=? AND iid=?", (json.dumps(kept), project_id, row["repository_id"], row["iid"]))
                elif kept != given:
                    db.execute("DELETE FROM measure_merges WHERE project_id=? AND repository_id=? AND iid=?", (project_id, row["repository_id"], row["iid"]))

    def erase(self, project_id: str) -> None:
        """Every fact about people. Settings and the log of who looked stay."""
        with self.connect() as db:
            for table in ("measure_commits", "measure_merges", "measure_bugs", "measure_exclusions", "measure_authors", "measure_sources"):
                db.execute(f"DELETE FROM {table} WHERE project_id=?", (project_id,))
