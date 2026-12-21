"""SQLite store for project handoff: assignments, identities, notes, transfers, holds and the work log
(@.archcore/project-handoff/project-handoff-and-re-entry.spec.md, Surface;
@.archcore/project-handoff/agent-work-log-and-attribution.spec.md, Surface).

One file, ``handoffs.sqlite``, in the snapshot root. Every table carries ``project_id`` so a project purge
in Data management removes its rows with one statement per table.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

TABLES = ("handoff_assignments", "handoff_identities", "handoff_notes", "handoff_note_versions",
          "handoff_transfers", "handoff_holds", "handoff_work_log")

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS handoff_assignments (
        assignment_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, subject TEXT NOT NULL, role TEXT NOT NULL,
        started_at TEXT NOT NULL, ended_at TEXT, start_revision_id TEXT, end_revision_id TEXT, end_commit_sha TEXT,
        last_seen_revision_id TEXT, last_seen_at TEXT, opened_by TEXT NOT NULL, closed_by TEXT)""",
    # At most one open assignment per member and project, so a late event and a reconcile cannot open two.
    """CREATE UNIQUE INDEX IF NOT EXISTS handoff_assignments_open
        ON handoff_assignments(project_id, subject) WHERE ended_at IS NULL""",
    "CREATE INDEX IF NOT EXISTS handoff_assignments_subject ON handoff_assignments(subject, project_id)",
    # Identities are a person's own addresses, not a project's; they have no project_id and are kept on purge.
    """CREATE TABLE IF NOT EXISTS handoff_identities (
        subject TEXT NOT NULL, email TEXT NOT NULL, source TEXT NOT NULL, added_at TEXT NOT NULL,
        PRIMARY KEY (subject, email))""",
    """CREATE TABLE IF NOT EXISTS handoff_notes (
        note_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, author_sub TEXT NOT NULL, successor_sub TEXT,
        assignment_id TEXT, status TEXT NOT NULL, sections_json TEXT NOT NULL, refs_json TEXT NOT NULL,
        drafted_by TEXT NOT NULL, model TEXT, baseline_revision_id TEXT, baseline_commit_sha TEXT,
        reviewed_by_author INTEGER NOT NULL DEFAULT 1, pending INTEGER NOT NULL DEFAULT 0, published_by TEXT,
        published_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS handoff_notes_project ON handoff_notes(project_id, status, published_at)",
    """CREATE TABLE IF NOT EXISTS handoff_note_versions (
        note_id TEXT NOT NULL, project_id TEXT NOT NULL, version INTEGER NOT NULL, sections_json TEXT NOT NULL,
        refs_json TEXT NOT NULL, edited_by TEXT NOT NULL, edited_at TEXT NOT NULL, PRIMARY KEY (note_id, version))""",
    """CREATE TABLE IF NOT EXISTS handoff_transfers (
        transfer_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL, project_id TEXT NOT NULL, note_id TEXT,
        item_kind TEXT NOT NULL, item_id TEXT NOT NULL, from_sub TEXT NOT NULL, to_sub TEXT NOT NULL,
        actor TEXT NOT NULL, at TEXT NOT NULL, undone_at TEXT, outcome TEXT NOT NULL, detail TEXT)""",
    "CREATE INDEX IF NOT EXISTS handoff_transfers_batch ON handoff_transfers(project_id, batch_id)",
    """CREATE TABLE IF NOT EXISTS handoff_holds (
        hold_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, revision_id TEXT NOT NULL, reason TEXT NOT NULL,
        ref_id TEXT NOT NULL, beneficiary_sub TEXT, moved_from_revision_id TEXT, moved_at TEXT,
        created_at TEXT NOT NULL, expires_at TEXT NOT NULL, released_at TEXT, release_reason TEXT)""",
    "CREATE INDEX IF NOT EXISTS handoff_holds_active ON handoff_holds(project_id, released_at, revision_id)",
    """CREATE TABLE IF NOT EXISTS handoff_work_log (
        entry_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, author_sub TEXT NOT NULL, client_name TEXT,
        client_version TEXT, branch TEXT, goal TEXT, done TEXT, decisions_json TEXT NOT NULL DEFAULT '[]',
        dropped_json TEXT NOT NULL DEFAULT '[]', open_json TEXT NOT NULL DEFAULT '[]',
        verification_ids_json TEXT NOT NULL DEFAULT '[]', commit_shas_json TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL, edited_at TEXT, deleted_at TEXT, expires_at TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS handoff_work_log_project ON handoff_work_log(project_id, created_at)",
    "CREATE TABLE IF NOT EXISTS handoff_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def store_path() -> Path:
    from data_admin.paths import sqlite_files

    return sqlite_files()["handoffs"]


class HandoffStore:
    """Opens (and on first use creates) ``handoffs.sqlite``. ``created`` is True when this call made the file."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else store_path()
        self.created = not self.path.exists()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            for statement in _SCHEMA:
                db.execute(statement)

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=10000")
        return _Transaction(db)

    def meta(self, key: str) -> str | None:
        with self.connect() as db:
            row = db.execute("SELECT value FROM handoff_meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO handoff_meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (key, value))


class _Transaction:
    """``with store.connect() as db``: one IMMEDIATE transaction, committed on success, always closed."""

    def __init__(self, db: sqlite3.Connection):
        self._db = db

    def __enter__(self) -> sqlite3.Connection:
        self._db.execute("BEGIN IMMEDIATE")
        return self._db

    def __exit__(self, kind, value, traceback) -> None:
        try:
            self._db.execute("ROLLBACK" if kind else "COMMIT")
        finally:
            self._db.close()
