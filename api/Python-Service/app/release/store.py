"""Records of the release gate (.archcore/release/release-readiness-gate.spec.md).

Finding acceptances (clause 16): an operator's recorded reason for letting a
`needs_acceptance` finding pass. An acceptance binds one finding on one regression check, and
also its evidence (`acceptance_key`) against that check's baseline revision, so the same
evidence on a later candidate of the same baseline is accepted too (clause 25). A new
baseline needs new acceptances, and every acceptance expires (F7). Expired rows stay stored
for audit; reads skip them unless asked.

Recorded baselines (clause 20): the commit an operator says runs in an environment, one
per project and environment; a new record replaces the old one.
"""
from __future__ import annotations

import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_EXPIRY_DAYS = 14
MAX_EXPIRY_DAYS = 90
MAX_REASON = 500
ENVIRONMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


def validate_environment(environment: str) -> None:
    if not isinstance(environment, str) or not ENVIRONMENT.fullmatch(environment):
        raise ValueError("Invalid environment name")


def validate_commit(project_id: str, commit_sha: str) -> None:
    from telemetry.snapshot import validate_scope

    if not isinstance(commit_sha, str):
        raise ValueError("Commit must be a full lowercase Git SHA")
    validate_scope(project_id, commit_sha)


def _default_path() -> Path:
    from infra.settings import settings

    root = Path(os.environ.get("TELEMETRY_SNAPSHOT_ROOT") or Path(settings.workspace_root).parent / "snapshots")
    root.mkdir(parents=True, exist_ok=True)
    return root / "release.sqlite"


def _at(now: datetime | None) -> datetime:
    return now or datetime.now(timezone.utc)


STATUS_QUEUE_DAYS = 7  # [assumption] release-gate-automation spec constraint
FINAL_OUTCOMES = ("pass", "block")


class ReleaseStore:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else _default_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS release_acceptances (
                project_id TEXT NOT NULL, check_id TEXT NOT NULL, finding_id TEXT NOT NULL,
                user TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
                PRIMARY KEY(project_id, check_id, finding_id))""")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(release_acceptances)")}
            for column in ("acceptance_key", "base_revision_id"):  # added for carried acceptances
                if column not in columns:
                    db.execute(f"ALTER TABLE release_acceptances ADD COLUMN {column} TEXT")
            db.execute("""CREATE TABLE IF NOT EXISTS release_baselines (
                project_id TEXT NOT NULL, environment TEXT NOT NULL, commit_sha TEXT NOT NULL,
                user TEXT NOT NULL, recorded_at TEXT NOT NULL, PRIMARY KEY(project_id, environment))""")
            # Commit statuses DIA posts itself (.archcore/release/release-gate-automation.spec.md clauses 3, 7-14).
            db.execute("""CREATE TABLE IF NOT EXISTS release_status_posts (
                project_id TEXT NOT NULL, environment TEXT NOT NULL, commit_sha TEXT NOT NULL,
                queued_at TEXT NOT NULL, posted_state TEXT, posted_outcome TEXT, posted_at TEXT,
                last_error TEXT, attempts INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(project_id, environment, commit_sha))""")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    # --- acceptances (clause 16, F7) ------------------------------------------------------------------

    def accept(self, project_id: str, check_id: str, finding_id: str, *, user: str, reason: str,
               days: int = DEFAULT_EXPIRY_DAYS, now: datetime | None = None, acceptance_key: str | None = None,
               base_revision_id: str | None = None) -> dict[str, Any]:
        """Record (or replace) the acceptance of one finding on one check."""
        reason = (reason or "").strip()
        if not all((project_id, check_id, finding_id)):
            raise ValueError("An acceptance names a project, a check and a finding.")
        if not user:
            raise ValueError("An acceptance names the user who accepted.")
        if not reason or len(reason) > MAX_REASON:
            raise ValueError(f"An acceptance needs a reason of 1–{MAX_REASON} characters.")
        if not 1 <= int(days) <= MAX_EXPIRY_DAYS:
            raise ValueError(f"An acceptance expires after 1–{MAX_EXPIRY_DAYS} days.")
        created = _at(now)
        row = (project_id, check_id, finding_id, user, reason, created.isoformat(),
               (created + timedelta(days=int(days))).isoformat(), acceptance_key, base_revision_id)
        with self._connect() as db:
            db.execute("INSERT OR REPLACE INTO release_acceptances (project_id, check_id, finding_id, user, reason, "
                       "created_at, expires_at, acceptance_key, base_revision_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
        return dict(zip(("project_id", "check_id", "finding_id", "user", "reason", "created_at", "expires_at",
                         "acceptance_key", "base_revision_id"), row))

    def acceptances(self, project_id: str, check_id: str, *, now: datetime | None = None,
                    include_expired: bool = False) -> list[dict[str, Any]]:
        """The check's acceptances, valid ones only unless ``include_expired``."""
        sql = "SELECT * FROM release_acceptances WHERE project_id=? AND check_id=?"
        params: tuple = (project_id, check_id)
        if not include_expired:
            sql += " AND expires_at > ?"
            params += (_at(now).isoformat(),)
        with self._connect() as db:
            return [dict(row) for row in db.execute(sql + " ORDER BY created_at, finding_id", params)]

    def acceptance(self, project_id: str, check_id: str, finding_id: str, *,
                   now: datetime | None = None) -> dict[str, Any] | None:
        """The valid acceptance of one finding, or None when absent or expired."""
        with self._connect() as db:
            row = db.execute("SELECT * FROM release_acceptances WHERE project_id=? AND check_id=? AND finding_id=? "
                             "AND expires_at > ?", (project_id, check_id, finding_id, _at(now).isoformat())).fetchone()
        return dict(row) if row else None

    def carried(self, project_id: str, base_revision_id: str, acceptance_key: str, *,
                now: datetime | None = None) -> dict[str, Any] | None:
        """The newest valid acceptance of the same evidence against the same baseline (clause 25), or None."""
        with self._connect() as db:
            row = db.execute("SELECT * FROM release_acceptances WHERE project_id=? AND base_revision_id=? "
                             "AND acceptance_key=? AND expires_at > ? ORDER BY created_at DESC LIMIT 1",
                             (project_id, base_revision_id, acceptance_key, _at(now).isoformat())).fetchone()
        return dict(row) if row else None

    # --- recorded baselines (clause 20) ---------------------------------------------------------------

    def record_baseline(self, project_id: str, environment: str, commit_sha: str, *, user: str,
                        now: datetime | None = None) -> dict[str, Any]:
        """Record (or replace) the commit an operator says runs in ``environment``."""
        validate_commit(project_id, commit_sha)
        validate_environment(environment)
        if not user:
            raise ValueError("A baseline names the user who recorded it.")
        row = (project_id, environment, commit_sha, user, _at(now).isoformat())
        with self._connect() as db:
            db.execute("INSERT OR REPLACE INTO release_baselines (project_id, environment, commit_sha, user, "
                       "recorded_at) VALUES (?, ?, ?, ?, ?)", row)
        return dict(zip(("project_id", "environment", "commit_sha", "user", "recorded_at"), row))

    def baselines(self, project_id: str) -> list[dict[str, Any]]:
        """Every recorded baseline of the project, by environment."""
        with self._connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM release_baselines WHERE project_id=? ORDER BY environment", (project_id,))]

    def baseline(self, project_id: str, environment: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM release_baselines WHERE project_id=? AND environment=?",
                             (project_id, environment)).fetchone()
        return dict(row) if row else None


    # --- commit statuses DIA posts (release-gate-automation spec 3, 7-14) ---------------------------

    def queue_status(self, project_id: str, environment: str, commit_sha: str, *,
                     now: datetime | None = None) -> None:
        validate_commit(project_id, commit_sha)
        validate_environment(environment)
        with self._connect() as db:
            db.execute("INSERT OR IGNORE INTO release_status_posts (project_id, environment, commit_sha, queued_at) "
                       "VALUES (?, ?, ?, ?)", (project_id, environment, commit_sha, _at(now).isoformat()))

    def pending_statuses(self, *, now: datetime | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Statuses younger than the queue window whose last posted outcome is not final (clause 14)."""
        since = (_at(now) - timedelta(days=STATUS_QUEUE_DAYS)).isoformat()
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM release_status_posts WHERE queued_at > ? AND (posted_outcome IS NULL OR posted_outcome "
                "NOT IN (?, ?)) ORDER BY queued_at LIMIT ?", (since, *FINAL_OUTCOMES, max(1, min(limit, 200)))).fetchall()
        return [dict(row) for row in rows]

    def ack_status(self, project_id: str, environment: str, commit_sha: str, *, state: str | None,
                   outcome: str | None, error: str | None = None, now: datetime | None = None) -> bool:
        """Record a posted status, or the error that kept it queued (clause 10). False when not queued."""
        with self._connect() as db:
            if error:
                cursor = db.execute("UPDATE release_status_posts SET last_error=?, attempts=attempts+1 WHERE "
                                    "project_id=? AND environment=? AND commit_sha=?",
                                    (error[:200], project_id, environment, commit_sha))
            else:
                cursor = db.execute("UPDATE release_status_posts SET posted_state=?, posted_outcome=?, posted_at=?, "
                                    "last_error=NULL, attempts=attempts+1 WHERE project_id=? AND environment=? "
                                    "AND commit_sha=?", (state, outcome, _at(now).isoformat(), project_id,
                                                         environment, commit_sha))
        return cursor.rowcount > 0


def default_store() -> ReleaseStore:
    """The store at the configured snapshot root (opened per call, like the feature stores)."""
    return ReleaseStore()
