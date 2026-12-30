"""Durable snapshot state, independent of legacy saved-analysis persistence."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4
from datetime import datetime, timedelta, timezone
from typing import Iterator

from infra.settings import settings
from telemetry.snapshot import (SOURCE_KINDS, Snapshot, is_git_reference, storage_id, validate_project_id,
                                validate_revision_id, validate_scope, validate_source_ref)


# The host reporter reconciles every 60 seconds. Treat a running row without a
# recent heartbeat as stale so a stopped Docker container cannot remain visible
# indefinitely when the reporter or its event stream is interrupted.
ACTIVE_DEPLOYMENT_MAX_AGE_SECONDS = 180


class SnapshotConflict(ValueError):
    """A clean project/commit already owns different source bytes."""


class SnapshotRegistry:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS snapshots (
                project_id TEXT NOT NULL, commit_sha TEXT NOT NULL,
                checksum TEXT NOT NULL, metadata TEXT NOT NULL,
                snapshot_key TEXT NOT NULL UNIQUE,
                state TEXT NOT NULL, archive_key TEXT, error_code TEXT,
                revision_id TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(project_id, commit_sha))""")
            columns = {row[1] for row in db.execute("PRAGMA table_info(snapshots)")}
            if "revision_id" not in columns:
                db.execute("ALTER TABLE snapshots ADD COLUMN revision_id TEXT")
            missing_revisions = db.execute(
                "SELECT project_id, commit_sha FROM snapshots WHERE revision_id IS NULL OR revision_id=''"
            ).fetchall()
            for row in missing_revisions:
                db.execute(
                    "UPDATE snapshots SET revision_id=? WHERE project_id=? AND commit_sha=?",
                    ("rev_" + uuid4().hex, row["project_id"], row["commit_sha"]),
                )
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS snapshots_revision_id_unique ON snapshots(revision_id)")
            # Revision lineage: what kind of source a revision is, when it arrived, the
            # commit a working tree started from, and the project revision it followed.
            for column in ("source_kind", "base_commit_sha", "parent_revision_id", "created_at"):
                if column not in columns:
                    db.execute(f"ALTER TABLE snapshots ADD COLUMN {column} TEXT")
            db.execute("UPDATE snapshots SET created_at=updated_at WHERE created_at IS NULL")
            db.execute("""UPDATE snapshots SET source_kind=CASE
                WHEN commit_sha LIKE 'upload\\_%' ESCAPE '\\' THEN 'upload'
                WHEN commit_sha LIKE 'wt\\_%' ESCAPE '\\' THEN 'working_tree' ELSE 'git' END
                WHERE source_kind IS NULL""")
            db.execute("CREATE INDEX IF NOT EXISTS snapshots_project_created ON snapshots(project_id, created_at)")
            db.execute("""CREATE TABLE IF NOT EXISTS deployments (
                host_id TEXT NOT NULL, container_id TEXT NOT NULL,
                project_id TEXT NOT NULL, environment TEXT NOT NULL, service TEXT NOT NULL,
                commit_sha TEXT NOT NULL, image_id TEXT NOT NULL,
                state TEXT NOT NULL, started_at TEXT, stopped_at TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(host_id, container_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS deployment_events (
                host_id TEXT NOT NULL, event_id TEXT NOT NULL,
                received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(host_id, event_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS index_jobs (
                project_id TEXT NOT NULL, commit_sha TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
                source_only INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(project_id, commit_sha))""")
            job_columns = {row[1] for row in db.execute("PRAGMA table_info(index_jobs)")}
            for column, ddl in (("stage", "TEXT"), ("percent", "INTEGER NOT NULL DEFAULT 0"), ("detail", "TEXT")):
                if column not in job_columns:
                    db.execute(f"ALTER TABLE index_jobs ADD COLUMN {column} {ddl}")
            if "reindex" not in job_columns:
                db.execute("ALTER TABLE index_jobs ADD COLUMN reindex INTEGER NOT NULL DEFAULT 0")
            if "source_only" not in job_columns:
                db.execute("ALTER TABLE index_jobs ADD COLUMN source_only INTEGER NOT NULL DEFAULT 0")
            # Work that goes on after a revision is ready (.archcore/knowledge-base/staged-indexing.spec.md).
            # A revision without a row was indexed before stages existed and has nothing left to do.
            db.execute("""CREATE TABLE IF NOT EXISTS index_stages (
                project_id TEXT NOT NULL, commit_sha TEXT NOT NULL, stage TEXT NOT NULL,
                state TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
                seconds REAL NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0, error TEXT, detail TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(project_id, commit_sha, stage))""")
            db.execute("""CREATE TABLE IF NOT EXISTS git_sources (
                user_id TEXT NOT NULL, project_id TEXT NOT NULL, repository TEXT NOT NULL UNIQUE,
                branch TEXT NOT NULL, credential_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'configured',
                last_commit_sha TEXT, last_revision_id TEXT, error_code TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(user_id, project_id), UNIQUE(repository, project_id))""")
            # Revocable working-tree upload grants: a desktop helper syncs one folder to one
            # project on behalf of the user who granted it (sync plan phase 6).
            if "remote_url" not in {row[1] for row in db.execute("PRAGMA table_info(git_sources)")}:
                # NULL means the repository is a github.com HTTPS owner/name, as before this column existed.
                db.execute("ALTER TABLE git_sources ADD COLUMN remote_url TEXT")
            # Per-source webhook secrets (git-source-handshake spec): a GitLab secret is kept only as its
            # SHA-256, a GitHub secret encrypted with the app key (telemetry.webhook_secrets).
            source_columns = {row[1] for row in db.execute("PRAGMA table_info(git_sources)")}
            for column in ("webhook_secret_sha256", "webhook_secret_enc", "webhook_secret_set_at",
                           "webhook_hook_id", "webhook_verified_at"):
                if column not in source_columns:
                    db.execute(f"ALTER TABLE git_sources ADD COLUMN {column} TEXT")
            # Tokens of outside services, encrypted (telemetry/connector_tokens.py). Projects can share a Git
            # credential, so its token goes when the last source that uses it is removed or gets another one.
            db.execute("""CREATE TABLE IF NOT EXISTS connector_tokens (
                connector TEXT NOT NULL, credential_id TEXT NOT NULL, token_enc TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(connector, credential_id))""")
            for name, event in (("removed", "DELETE"), ("replaced", "UPDATE OF credential_id")):
                db.execute(f"""CREATE TRIGGER IF NOT EXISTS git_source_token_{name} AFTER {event} ON git_sources BEGIN
                    DELETE FROM connector_tokens WHERE connector='git' AND credential_id=OLD.credential_id
                        AND NOT EXISTS (SELECT 1 FROM git_sources WHERE credential_id=OLD.credential_id); END""")
            db.execute("""CREATE TABLE IF NOT EXISTS working_tree_grants (
                grant_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, user_json TEXT NOT NULL,
                token_sha256 TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                revoked_at TEXT, last_upload_at TEXT, last_status TEXT, last_revision_id TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS runtime_settings (
                setting_key TEXT PRIMARY KEY, setting_value TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.root / "snapshots.sqlite", timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def get_runtime_setting(self, key: str) -> dict | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT setting_value, updated_at FROM runtime_settings WHERE setting_key=?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        try:
            value = json.loads(row["setting_value"])
        except (TypeError, ValueError):
            return None
        return {"value": value, "updated_at": row["updated_at"]}

    def update_runtime_setting(self, key: str, change) -> dict:
        """Read-modify-write one setting under an immediate lock, so concurrent writers cannot lose updates."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT setting_value FROM runtime_settings WHERE setting_key=?", (key,)).fetchone()
            try:
                current = json.loads(row["setting_value"]) if row else None
            except (TypeError, ValueError):
                current = None
            value = change(current)
            db.execute(
                """INSERT INTO runtime_settings(setting_key, setting_value) VALUES (?, ?)
                   ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value,
                   updated_at=CURRENT_TIMESTAMP""",
                (key, json.dumps(value, separators=(",", ":"), sort_keys=True)))
        return value

    def set_runtime_setting(self, key: str, value: dict) -> None:
        encoded = json.dumps(value, separators=(",", ":"), sort_keys=True)
        with self._connect() as db:
            db.execute(
                """INSERT INTO runtime_settings(setting_key, setting_value) VALUES (?, ?)
                   ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value,
                   updated_at=CURRENT_TIMESTAMP""",
                (key, encoded),
            )

    @contextmanager
    def lock(self, project_id: str, commit_sha: str, *, blocking: bool = True) -> Iterator[None]:
        # File locks serialize retries across threads/processes and release on
        # process death. A retry can safely resume interrupted indexing.
        path = self.root / (storage_id(project_id, commit_sha, "") + ".lock")
        with path.open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def get(self, project_id: str, commit_sha: str) -> dict:
        # The historical SQL key column stores source references, including uploads.
        validate_source_ref(project_id, commit_sha)
        with self._connect() as db:
            row = db.execute("SELECT * FROM snapshots WHERE project_id=? AND commit_sha=?",
                             (project_id, commit_sha)).fetchone()
        if row is None:
            return {"project_id": project_id, "source_ref": commit_sha,
                    "commit_sha": commit_sha if is_git_reference(commit_sha) else None, "state": "awaiting_source"}
        return self._row_result(row)

    @staticmethod
    def _row_result(row: sqlite3.Row) -> dict:
        metadata = json.loads(row["metadata"])
        keys = row.keys()
        result = {**metadata, "revision_id": row["revision_id"], "state": row["state"], "error_code": row["error_code"],
                  "updated_at": row["updated_at"],
                  **{key: row[key] for key in ("source_kind", "base_commit_sha", "parent_revision_id", "created_at")
                     if key in keys}}
        if row["state"] == "ready":
            result["collection_name"] = "snapshot_" + storage_id(row["project_id"], row["commit_sha"], "")
        return result

    def latest_ready(self, project_id: str, kinds: tuple[str, ...] = SOURCE_KINDS) -> dict | None:
        """The project's newest ready revision of the given source kinds, or None."""
        validate_project_id(project_id)
        if not kinds or any(kind not in SOURCE_KINDS for kind in kinds):
            raise ValueError("Invalid source kinds")
        marks = ",".join("?" for _ in kinds)
        with self._connect() as db:
            row = db.execute(
                f"""SELECT * FROM snapshots WHERE project_id=? AND state='ready' AND source_kind IN ({marks})
                    ORDER BY created_at DESC, rowid DESC LIMIT 1""", (project_id, *kinds)).fetchone()
        return self._row_result(row) if row else None

    def ready_revisions_by_project(self, per_project: int = 10) -> dict[str, list[dict]]:
        """Each project's ready revisions, newest first, for the chat revision picker."""
        with self._connect() as db:
            rows = db.execute("SELECT * FROM snapshots WHERE state='ready' ORDER BY project_id, created_at DESC, rowid DESC").fetchall()
        result: dict[str, list[dict]] = {}
        for row in rows:
            items = result.setdefault(row["project_id"], [])
            if len(items) < per_project:
                items.append(self._row_result(row))
        return result

    def revisions_by_project(self, per_project: int = 20) -> dict[str, list[dict]]:
        """Each project's revisions in any state, newest first, for the app-wide project switcher."""
        with self._connect() as db:
            rows = db.execute("SELECT * FROM snapshots ORDER BY project_id, created_at DESC, rowid DESC").fetchall()
        result: dict[str, list[dict]] = {}
        for row in rows:
            items = result.setdefault(row["project_id"], [])
            if len(items) < per_project:
                items.append(self._row_result(row))
        return result

    def project_revisions(self, project_id: str) -> list[dict]:
        """All revisions of a project, newest first."""
        validate_project_id(project_id)
        with self._connect() as db:
            rows = db.execute("SELECT * FROM snapshots WHERE project_id=? ORDER BY created_at DESC, rowid DESC",
                              (project_id,)).fetchall()
        return [self._row_result(row) for row in rows]

    def get_by_revision_id(self, project_id: str, revision_id: str) -> dict | None:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM snapshots WHERE project_id=? AND revision_id=?",
                (project_id, revision_id),
            ).fetchone()
        if row is None:
            return None
        return self._row_result(row)

    def archive_key(self, project_id: str, commit_sha: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT archive_key FROM snapshots WHERE project_id=? AND commit_sha=?", (project_id, commit_sha)).fetchone()
        return row["archive_key"] if row else None

    def has_deployment(self, project_id: str, commit_sha: str) -> bool:
        with self._connect() as db:
            return db.execute("SELECT 1 FROM deployments WHERE project_id=? AND commit_sha=? AND state='running' "
                              "AND datetime(updated_at) >= datetime('now', ?) LIMIT 1",
                              (project_id, commit_sha, f"-{ACTIVE_DEPLOYMENT_MAX_AGE_SECONDS} seconds")).fetchone() is not None

    def runtime_projects(self) -> list[dict]:
        """List source snapshots with their current, allow-listed deployments."""
        with self._connect() as db:
            snapshots = db.execute("""SELECT project_id, commit_sha, revision_id, state, updated_at, metadata
                FROM snapshots ORDER BY project_id, updated_at DESC""").fetchall()
            deployments = db.execute("""SELECT d.container_id, d.project_id, d.environment, d.service,
                d.commit_sha, s.revision_id, d.image_id, d.state, d.updated_at FROM deployments d
                LEFT JOIN snapshots s ON s.project_id=d.project_id AND s.commit_sha=d.commit_sha
                WHERE d.state='running' AND datetime(d.updated_at) >= datetime('now', ?)
                ORDER BY d.project_id, d.service, d.container_id""",
                (f"-{ACTIVE_DEPLOYMENT_MAX_AGE_SECONDS} seconds",)).fetchall()
        active: dict[str, list[dict]] = {}
        for row in deployments:
            active.setdefault(row["project_id"], []).append(dict(row))
        result = []
        for row in snapshots:
            containers = active.get(row["project_id"], [])
            metadata = json.loads(row["metadata"])
            matching = [item for item in containers if item["commit_sha"] == row["commit_sha"]]
            result.append({
                **metadata,
                "revision_id": row["revision_id"],
                "state": row["state"],
                "updated_at": row["updated_at"],
                "containers": matching,
                "running_containers": len(matching),
                "running_project_containers": len(containers),
                "running_commit_shas": sorted({item["commit_sha"] for item in containers}),
                "deployment_mismatch": bool(containers) and not matching,
            })
        known = {row["project_id"] for row in snapshots}
        for project_id, containers in active.items():
            if project_id in known:
                continue
            result.append({
                "project_id": project_id,
                "commit_sha": None,
                "revision_id": None,
                "state": "awaiting_source",
                "containers": containers,
                "running_containers": 0,
                "running_project_containers": len(containers),
                "running_commit_shas": sorted({item["commit_sha"] for item in containers}),
                "deployment_mismatch": True,
            })
        return result

    def running_deployments(self, project_id: str, commit_sha: str | None = None) -> list[dict]:
        query = """SELECT d.host_id, d.container_id, d.project_id, d.environment, d.service, d.commit_sha,
            s.revision_id, d.image_id, d.state, d.updated_at FROM deployments d
            LEFT JOIN snapshots s ON s.project_id=d.project_id AND s.commit_sha=d.commit_sha
            WHERE d.project_id=? AND d.state='running'
            AND datetime(d.updated_at) >= datetime('now', ?)"""
        values: tuple = (project_id, f"-{ACTIVE_DEPLOYMENT_MAX_AGE_SECONDS} seconds")
        if commit_sha:
            query += " AND d.commit_sha=?"
            values += (commit_sha,)
        query += " ORDER BY environment, service, container_id"
        with self._connect() as db:
            return [dict(row) for row in db.execute(query, values).fetchall()]

    def report_deployments(self, host_id: str, containers: list[dict], *, inventory: bool = False) -> list[tuple[str, str]]:
        """Idempotently upsert allow-listed records; inventory also closes missing host mappings."""
        return self.report_deployment_changes(host_id, containers, inventory=inventory)[0]

    def report_deployment_changes(
        self, host_id: str, containers: list[dict], *, inventory: bool = False,
    ) -> tuple[list[tuple[str, str]], bool]:
        """Like report_deployments, and also says whether any deployment record actually changed."""
        now = datetime.now(timezone.utc).isoformat()
        fields = ("project_id", "environment", "service", "commit_sha", "image_id", "state")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            seen = {item["container_id"] for item in containers}
            existing = {row["container_id"]: tuple(row[name] for name in fields) for row in db.execute(
                "SELECT container_id, project_id, environment, service, commit_sha, image_id, state FROM deployments WHERE host_id=?",
                (host_id,)).fetchall()}
            changed = any(existing.get(item["container_id"]) != tuple(item[name] for name in fields) for item in containers)
            if inventory:
                rows = db.execute("SELECT container_id, project_id, commit_sha FROM deployments WHERE host_id=? AND state='running'", (host_id,)).fetchall()
                for row in rows:
                    if row["container_id"] not in seen:
                        changed = True
                        db.execute("UPDATE deployments SET state='stopped', stopped_at=?, updated_at=CURRENT_TIMESTAMP WHERE host_id=? AND container_id=? AND state='running'",
                                   (now, host_id, row["container_id"]))
            for item in containers:
                db.execute("""INSERT INTO deployments(host_id, container_id, project_id, environment, service, commit_sha,
                           image_id, state, started_at, stopped_at) VALUES(?,?,?,?,?,?,?,?, ?, ?)
                           ON CONFLICT(host_id,container_id) DO UPDATE SET project_id=excluded.project_id,
                           environment=excluded.environment,service=excluded.service,commit_sha=excluded.commit_sha,image_id=excluded.image_id,
                           started_at=CASE WHEN deployments.state!='running' THEN excluded.started_at ELSE deployments.started_at END,
                           state=excluded.state,stopped_at=excluded.stopped_at,updated_at=CURRENT_TIMESTAMP""",
                           (host_id, item["container_id"], item["project_id"], item["environment"], item["service"],
                            item["commit_sha"], item["image_id"], item["state"],
                            now if item["state"] == "running" else None,
                            now if item["state"] == "stopped" else None))
            return list(dict.fromkeys((item["project_id"], item["commit_sha"]) for item in containers)), changed

    def mark_event(self, host_id: str, event_id: str) -> bool:
        with self._connect() as db:
            cur = db.execute("INSERT OR IGNORE INTO deployment_events(host_id,event_id) VALUES(?,?)", (host_id, event_id))
            return cur.rowcount == 1

    def has_event(self, host_id: str, event_id: str) -> bool:
        with self._connect() as db:
            return db.execute("SELECT 1 FROM deployment_events WHERE host_id=? AND event_id=?", (host_id, event_id)).fetchone() is not None

    def queue_if_deployable(
        self, project_id: str, commit_sha: str, *, retry_failed: bool = False
    ) -> bool:
        with self._connect() as db:
            row = db.execute(
                "SELECT s.state,s.archive_key,j.state AS job_state "
                "FROM snapshots s LEFT JOIN index_jobs j "
                "ON j.project_id=s.project_id AND j.commit_sha=s.commit_sha "
                "WHERE s.project_id=? AND s.commit_sha=?",
                (project_id, commit_sha),
            ).fetchone()
            if not row or not row["archive_key"] or row["state"] in ("ready", "deleting"):
                return False
            if row["job_state"] == "running":
                return False
            if (row["state"] == "failed" or row["job_state"] == "failed") and not retry_failed:
                return False
            if not db.execute("SELECT 1 FROM deployments WHERE project_id=? AND commit_sha=? AND state='running' "
                              "AND datetime(updated_at) >= datetime('now', ?) LIMIT 1",
                              (project_id, commit_sha, f"-{ACTIVE_DEPLOYMENT_MAX_AGE_SECONDS} seconds")).fetchone():
                db.execute("UPDATE snapshots SET state='awaiting_deployment',updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=? AND state NOT IN ('awaiting_deployment','failed','ready')", (project_id, commit_sha))
                return False
            db.execute("INSERT OR IGNORE INTO index_jobs(project_id,commit_sha) VALUES(?,?)", (project_id, commit_sha))
            db.execute("UPDATE index_jobs SET state='queued',updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=? AND state='failed'", (project_id, commit_sha))
            db.execute("UPDATE snapshots SET state='queued',updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=? AND state!='ready'", (project_id, commit_sha))
            return True

    def claim_job(self) -> tuple[str, str] | None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._requeue_interrupted_stages(db)
            ready = db.execute("""SELECT s.project_id,s.commit_sha FROM snapshots s WHERE s.archive_key IS NOT NULL
                AND s.state NOT IN ('ready','failed','deleting') AND EXISTS (SELECT 1 FROM deployments d
                    WHERE d.project_id=s.project_id AND d.commit_sha=s.commit_sha AND d.state='running')""").fetchall()
            for row in ready:
                db.execute("INSERT OR IGNORE INTO index_jobs(project_id,commit_sha) VALUES(?,?)", tuple(row))
                db.execute("UPDATE snapshots SET state='queued',updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=? AND state NOT IN ('ready','failed','deleting')", tuple(row))
            row = self._next_job(db)
            if row:
                db.execute("UPDATE index_jobs SET state='running',attempts=attempts+1,updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=?", tuple(row))
                db.execute("UPDATE snapshots SET state='indexing',updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=?", tuple(row))
                return tuple(row)
        return None

    @staticmethod
    def _next_job(db: sqlite3.Connection) -> sqlite3.Row | None:
        return db.execute("""SELECT j.project_id,j.commit_sha FROM index_jobs j
            WHERE j.state IN ('queued','running') AND EXISTS (SELECT 1 FROM snapshots s WHERE s.project_id=j.project_id AND s.commit_sha=j.commit_sha AND s.state!='deleting') AND (j.source_only=1 OR EXISTS (
                SELECT 1 FROM deployments d WHERE d.project_id=j.project_id
                AND d.commit_sha=j.commit_sha AND d.state='running'))
            ORDER BY j.updated_at LIMIT 1""").fetchone()

    def finish_job(self, project_id: str, commit_sha: str, *, success: bool, error_code: str | None = None,
                   embeddings: tuple[int, int] | None = None) -> None:
        """End an index job. ``embeddings`` counts the chunks that have one and all chunks; None means that the
        revision has no chunks. The work that is left (references, missing embeddings) is queued in the same
        transaction that makes the revision ready, so nobody sees it ready with none queued."""
        with self._connect() as db:
            db.execute("DELETE FROM index_stages WHERE project_id=? AND commit_sha=?", (project_id, commit_sha))
            job = db.execute("SELECT state FROM index_jobs WHERE project_id=? AND commit_sha=?",
                             (project_id, commit_sha)).fetchone()
            if job and job["state"] == "cancelled":
                # The user cancelled: the job stays cancelled and the revision can be indexed again.
                db.execute("UPDATE snapshots SET state='failed',error_code='indexing_cancelled',updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=? AND state!='deleting'",
                           (project_id, commit_sha))
                return
            if job and job["state"] == "superseded":
                # A newer working tree replaced this one while it indexed; retention removes it.
                db.execute("UPDATE snapshots SET state='superseded',updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=? AND state!='deleting'",
                           (project_id, commit_sha))
                return
            state = 'done' if success else 'failed'
            db.execute("UPDATE index_jobs SET state=?,reindex=0,stage=NULL,percent=0,detail=NULL,updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=?", (state, project_id, commit_sha))
            db.execute("UPDATE snapshots SET state=?,error_code=?,updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=?",
                       ('ready' if success else 'failed', None if success else (error_code or 'snapshot_indexing_failed'), project_id, commit_sha))
            if success and embeddings is not None:
                # Working trees change every few minutes; language servers would never catch up with them.
                db.execute("INSERT INTO index_stages(project_id,commit_sha,stage,state) VALUES(?,?,?,?)",
                           (project_id, commit_sha, REFERENCES, "skipped" if commit_sha.startswith("wt_") else "pending"))
                done, total = embeddings
                state, error = (("complete", None) if done >= total else
                                ("skipped", NO_EMBEDDING_MODEL) if settings.embedding_provider == "none" else ("pending", None))
                db.execute("INSERT INTO index_stages(project_id,commit_sha,stage,state,done,total,error) VALUES(?,?,?,?,?,?,?)",
                           (project_id, commit_sha, EMBEDDINGS, state, done, total, error))

    # --- stages after ready -------------------------------------------------

    @staticmethod
    def _requeue_interrupted_stages(db: sqlite3.Connection) -> None:
        """The caller holds the index-worker lock, so a stage still marked running died with its process."""
        db.execute("UPDATE index_stages SET state='pending' WHERE state='running'")

    def claim_stage(self) -> tuple[str, str, str] | None:
        """``(project, source reference, stage)`` to work on now, newest revision first and its references before its
        embeddings; None while an index job waits. Call it only with the index-worker lock held. A failed stage is
        tried again after a growing pause."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._requeue_interrupted_stages(db)
            if self._next_job(db):
                return None
            rows = db.execute("""SELECT g.project_id,g.commit_sha,g.stage,g.state,g.attempts,
                    (julianday('now') - julianday(g.updated_at)) * 1440 AS minutes
                FROM index_stages g JOIN snapshots s ON s.project_id=g.project_id AND s.commit_sha=g.commit_sha
                WHERE g.state IN ('pending','failed') AND s.state='ready'
                ORDER BY s.created_at DESC, s.rowid DESC, g.stage=? DESC""", (REFERENCES,)).fetchall()
            for row in rows:
                if row["state"] == "failed" and row["minutes"] < retry_delay_minutes(row["attempts"]):
                    continue
                claimed = (row["project_id"], row["commit_sha"], row["stage"])
                db.execute("""UPDATE index_stages SET state='running',error=NULL,updated_at=CURRENT_TIMESTAMP
                    WHERE project_id=? AND commit_sha=? AND stage=?""", claimed)
                return claimed
        return None

    def advance_stage(self, project_id: str, source_ref: str, stage: str, *, done: int, total: int,
                      seconds: float = 0.0) -> str:
        """Record a running stage's progress and say what to do next: ``continue``, ``pause`` (an index job
        waits) or ``stop`` (cancelled, superseded, or the revision is no longer ready)."""
        with self._connect() as db:
            running = db.execute("""UPDATE index_stages SET done=?,total=?,seconds=seconds+?,updated_at=CURRENT_TIMESTAMP
                WHERE project_id=? AND commit_sha=? AND stage=? AND state='running' AND EXISTS (SELECT 1 FROM snapshots s
                    WHERE s.project_id=index_stages.project_id AND s.commit_sha=index_stages.commit_sha AND s.state='ready')""",
                                 (done, total, seconds, project_id, source_ref, stage)).rowcount
            if not running:
                return "stop"
            return "pause" if self._next_job(db) else "continue"

    def end_stage(self, project_id: str, source_ref: str, stage: str, state: str, *, error: str | None = None,
                  progressed: bool = False) -> None:
        """Leave a running stage as ``pending`` (to go on later), ``complete``, ``partial``, ``skipped`` or ``failed``.

        A stage stopped meanwhile keeps its state. The pause after a failure starts small again when the run
        ``progressed``, such as with a provider that allows a number of requests per day."""
        with self._connect() as db:
            db.execute("""UPDATE index_stages SET state=?,error=?,updated_at=CURRENT_TIMESTAMP,
                attempts=CASE WHEN ?='failed' THEN CASE WHEN ? THEN 1 ELSE attempts+1 END
                              WHEN ?='complete' THEN 0 ELSE attempts END
                WHERE project_id=? AND commit_sha=? AND stage=? AND state='running'""",
                       (state, error, state, progressed, state, project_id, source_ref, stage))

    def embeddings_published(self, collection: str) -> None:
        """Every chunk of the revision behind ``snapshot_<key>`` has an embedding in a collection of its own (a Cohere
        generation). Its embeddings stage has nothing left to do, whatever state it is in; a running one stops."""
        with self._connect() as db:
            db.execute("""UPDATE index_stages SET state='complete',done=total,error=NULL,attempts=0,updated_at=CURRENT_TIMESTAMP
                WHERE stage=? AND EXISTS (SELECT 1 FROM snapshots s WHERE s.snapshot_key=?
                    AND s.project_id=index_stages.project_id AND s.commit_sha=index_stages.commit_sha)""",
                       (EMBEDDINGS, collection.removeprefix("snapshot_")))

    def stage_state(self, project_id: str, source_ref: str, stage: str) -> dict:
        """``{done, total, detail}`` of a stage; ``detail`` is what its last run saved for the next one."""
        with self._connect() as db:
            row = db.execute("SELECT done,total,detail FROM index_stages WHERE project_id=? AND commit_sha=? AND stage=?",
                             (project_id, source_ref, stage)).fetchone()
        return {"done": row["done"], "total": row["total"], "detail": json.loads(row["detail"] or "{}")} if row \
            else {"done": 0, "total": 0, "detail": {}}

    def save_stage_detail(self, project_id: str, source_ref: str, stage: str, detail: dict) -> None:
        with self._connect() as db:
            db.execute("UPDATE index_stages SET detail=? WHERE project_id=? AND commit_sha=? AND stage=?",
                       (json.dumps(detail), project_id, source_ref, stage))

    def has_newest_references(self, project_id: str, source_ref: str) -> bool:
        """Whether no newer revision of the project has looked for references: only then does the next one build on this."""
        with self._connect() as db:
            return db.execute("""SELECT 1 FROM index_stages g JOIN snapshots s ON s.project_id=g.project_id AND s.commit_sha=g.commit_sha
                JOIN snapshots own ON own.project_id=s.project_id AND own.commit_sha=?
                WHERE s.project_id=? AND g.stage=? AND g.detail IS NOT NULL AND (s.created_at, s.rowid) > (own.created_at, own.rowid)
                LIMIT 1""", (source_ref, project_id, REFERENCES)).fetchone() is None

    @staticmethod
    def _stop_stages(db: sqlite3.Connection, project_id: str, source_ref: str, reason: str) -> int:
        """End the revision's unfinished stages; what they made stays. Only ``continue_index`` starts them again."""
        return db.execute("""UPDATE index_stages SET state=CASE WHEN done>0 THEN 'partial' ELSE 'skipped' END,
            error=?,updated_at=CURRENT_TIMESTAMP
            WHERE project_id=? AND commit_sha=? AND state IN ('pending','running','failed')""",
                          (reason, project_id, source_ref)).rowcount

    def index_stages(self, revision_id: str | None = None) -> dict[str, list[dict]]:
        """The stages by revision ID, of every revision or of one."""
        where, values = ("WHERE s.revision_id=?", (revision_id,)) if revision_id else ("", ())
        result: dict[str, list[dict]] = {}
        with self._connect() as db:
            for row in db.execute(f"""SELECT s.revision_id,g.stage,g.state,g.done,g.total,g.error FROM index_stages g
                    JOIN snapshots s ON s.project_id=g.project_id AND s.commit_sha=g.commit_sha {where} ORDER BY g.rowid""", values):
                result.setdefault(row["revision_id"], []).append(
                    {key: row[key] for key in ("stage", "state", "done", "total", "error")})
        return result

    def unfinished_stages(self, revision_id: str) -> list[dict]:
        """The stages that still add to this revision's index. A failed one counts as finished: its retry may take hours."""
        return [stage for stage in self.index_stages(revision_id).get(revision_id, [])
                if stage["state"] in ("pending", "running")]

    def references_gap(self, revision_id: str) -> str | None:
        """``pending``, ``failed`` or ``stopped`` when this revision's precise references were not looked for to the
        end; None when they were, or are never looked for (working trees, revisions from before the stages)."""
        for stage in self.index_stages(revision_id).get(revision_id, []):
            if stage["stage"] == REFERENCES:
                if stage["state"] in ("pending", "running"):
                    return "pending"
                return "failed" if stage["state"] == "failed" else "stopped" if stage["error"] else None
        return None

    def embedding_coverage(self, collection: str) -> dict | None:
        """``{done, total}`` when chunks of the revision behind ``snapshot_<key>`` have no embedding; else None."""
        with self._connect() as db:
            row = db.execute("""SELECT g.done,g.total FROM index_stages g JOIN snapshots s
                ON s.project_id=g.project_id AND s.commit_sha=g.commit_sha
                WHERE s.snapshot_key=? AND g.stage=? AND g.done<g.total""",
                             (collection.removeprefix("snapshot_"), EMBEDDINGS)).fetchone()
        return {"done": row["done"], "total": row["total"]} if row else None

    def expired_archives(self) -> list[tuple[str, str, str]]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        with self._connect() as db:
            rows = db.execute("SELECT project_id,commit_sha,archive_key FROM snapshots WHERE state IN ('awaiting_deployment','awaiting_source') AND archive_key IS NOT NULL AND updated_at < ?", (cutoff,)).fetchall()
            return [(r['project_id'],r['commit_sha'],r['archive_key']) for r in rows]

    def forget_expired_archive(self, project_id: str, commit_sha: str, key: str) -> None:
        with self._connect() as db:
            db.execute("UPDATE snapshots SET archive_key=NULL,state='awaiting_source',updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=? AND archive_key=? AND state IN ('awaiting_deployment','awaiting_source')",
                       (project_id, commit_sha, key))

    def stopped_deployments_before(self, days: int = 7) -> None:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self._connect() as db:
            db.execute("DELETE FROM deployments WHERE state='stopped' AND stopped_at < ?", (cutoff,))
            db.execute("DELETE FROM deployment_events WHERE received_at < datetime('now','-7 days')")

    def register(self, snapshot: Snapshot, *, base_commit_sha: str | None = None,
                 commit: dict[str, str] | None = None) -> None:
        """Record a revision once; repeats of the same source bytes are no-ops.

        ``base_commit_sha`` is the commit a working tree started from. It is lineage
        metadata only and never becomes the revision's ``commit_sha``.
        ``commit`` is who committed it, when, and on which branch (``telemetry.commit_meta``);
        a repeat registration adds it when the first one had none. A repeat from another branch only adds that branch
        to ``branches``: a fast-forward puts one commit on several.
        """
        if base_commit_sha is not None:
            if not snapshot.dirty:
                raise ValueError("Only working-tree revisions record a base commit")
            validate_scope(snapshot.project_id, base_commit_sha)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT checksum,state FROM snapshots WHERE project_id=? AND commit_sha=?",
                             (snapshot.project_id, snapshot.reference)).fetchone()
            if row and row["checksum"] != snapshot.source_archive_sha256:
                raise SnapshotConflict("This clean snapshot already has a different source archive")
            if row and row["state"] == "deleting":
                raise SnapshotConflict("This revision is being removed. Retry after removal finishes.")
            parent = db.execute("""SELECT revision_id FROM snapshots WHERE project_id=? AND state='ready'
                ORDER BY created_at DESC, rowid DESC LIMIT 1""", (snapshot.project_id,)).fetchone()
            db.execute("""INSERT OR IGNORE INTO snapshots
                (project_id, commit_sha, checksum, metadata, snapshot_key, state, revision_id,
                 source_kind, base_commit_sha, parent_revision_id, created_at)
                VALUES (?, ?, ?, ?, ?, 'awaiting_source', ?, ?, ?, ?, ?)""",
                (snapshot.project_id, snapshot.reference, snapshot.source_archive_sha256,
                 json.dumps(snapshot.metadata()), snapshot.key, "rev_" + uuid4().hex,
                 snapshot.source_kind, base_commit_sha, parent["revision_id"] if parent else None,
                 datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")))
            if commit:
                stored = db.execute("SELECT metadata FROM snapshots WHERE project_id=? AND commit_sha=?",
                                    (snapshot.project_id, snapshot.reference)).fetchone()
                metadata = json.loads(stored["metadata"])
                changed = {**metadata, "commit": metadata.get("commit") or commit}
                branch, known = commit.get("branch"), metadata.get("branches") or [changed["commit"].get("branch")]
                if branch and branch not in known:
                    changed["branches"] = [*filter(None, known), branch]
                if changed != metadata:
                    db.execute("UPDATE snapshots SET metadata=? WHERE project_id=? AND commit_sha=?",
                               (json.dumps(changed), snapshot.project_id, snapshot.reference))

    def save_git_source(self, user_id: str, project_id: str, repository: str, branch: str,
                        credential_id: str, remote_url: str | None = None) -> dict:
        if not user_id or len(user_id) > 512:
            raise ValueError("Invalid user identity")
        validate_project_id(project_id)
        try:
            with self._connect() as db:
                db.execute("""INSERT INTO git_sources(user_id,project_id,repository,branch,credential_id,remote_url,status)
                    VALUES(?,?,?,?,?,?,'configured') ON CONFLICT(user_id,project_id) DO UPDATE SET
                    repository=excluded.repository, branch=excluded.branch, credential_id=excluded.credential_id,
                    remote_url=excluded.remote_url,
                    status='configured',
                    last_commit_sha=CASE WHEN git_sources.repository!=excluded.repository OR git_sources.branch!=excluded.branch OR git_sources.remote_url IS NOT excluded.remote_url THEN NULL ELSE git_sources.last_commit_sha END,
                    last_revision_id=CASE WHEN git_sources.repository!=excluded.repository OR git_sources.branch!=excluded.branch OR git_sources.remote_url IS NOT excluded.remote_url THEN NULL ELSE git_sources.last_revision_id END,
                    error_code=NULL, updated_at=CURRENT_TIMESTAMP""",
                    (user_id, project_id, repository, branch, credential_id, remote_url))
        except sqlite3.IntegrityError as exc:
            raise ValueError("This repository is already connected to another project.") from exc
        return self.get_git_source(user_id, project_id)

    def get_git_source(self, user_id: str, project_id: str) -> dict | None:
        validate_project_id(project_id)
        with self._connect() as db:
            row = db.execute("SELECT * FROM git_sources WHERE user_id=? AND project_id=?",
                             (user_id, project_id)).fetchone()
        return dict(row) if row else None

    def list_git_sources(self) -> list[dict]:
        """Every configured Git source, for the scheduled reconcile of missed webhooks."""
        with self._connect() as db:
            rows = db.execute("SELECT * FROM git_sources ORDER BY project_id").fetchall()
        return [dict(row) for row in rows]

    def git_sources_of(self, user_id: str) -> list[dict]:
        """The Git sources one user configured, across their projects."""
        with self._connect() as db:
            rows = db.execute("SELECT * FROM git_sources WHERE user_id=? ORDER BY project_id", (user_id,)).fetchall()
        return [dict(row) for row in rows]

    def git_source_for_repository(self, repository: str) -> dict | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM git_sources WHERE repository=? ORDER BY updated_at DESC LIMIT 1",
                             (repository,)).fetchone()
        return dict(row) if row else None

    def has_git_credential(self, project_id: str, credential_id: str) -> bool:
        with self._connect() as db:
            return db.execute("SELECT 1 FROM git_sources WHERE project_id=? AND credential_id=?",
                              (project_id, credential_id)).fetchone() is not None

    def save_connector_token(self, connector: str, credential_id: str, token_enc: str) -> None:
        with self._connect() as db:
            db.execute("""INSERT INTO connector_tokens(connector, credential_id, token_enc) VALUES (?,?,?)
                ON CONFLICT(connector, credential_id) DO UPDATE SET token_enc=excluded.token_enc,
                updated_at=CURRENT_TIMESTAMP""", (connector, credential_id, token_enc))

    def connector_token(self, connector: str, credential_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT token_enc FROM connector_tokens WHERE connector=? AND credential_id=?",
                             (connector, credential_id)).fetchone()
        return row["token_enc"] if row else None

    def delete_connector_token(self, connector: str, credential_id: str) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM connector_tokens WHERE connector=? AND credential_id=?", (connector, credential_id))

    def set_webhook_secret(self, user_id: str, project_id: str, *, secret_sha256: str | None,
                           secret_enc: str | None, hook_id: str | None = None) -> bool:
        """Replace one source's webhook secret (and its provider hook id, when given); False when no such source."""
        validate_project_id(project_id)
        with self._connect() as db:
            changed = db.execute("""UPDATE git_sources SET webhook_secret_sha256=?, webhook_secret_enc=?,
                webhook_secret_set_at=CURRENT_TIMESTAMP, webhook_verified_at=NULL,
                webhook_hook_id=COALESCE(?, webhook_hook_id) WHERE user_id=? AND project_id=?""",
                (secret_sha256, secret_enc, hook_id, user_id, project_id)).rowcount
        return bool(changed)

    def mark_webhook_verified(self, repository: str) -> None:
        """Stamp the source a verified webhook arrived for (handshake delivery check)."""
        with self._connect() as db:
            db.execute("UPDATE git_sources SET webhook_verified_at=CURRENT_TIMESTAMP WHERE repository=?", (repository,))

    def update_git_source_status(self, user_id: str, project_id: str, *, status: str,
                                 commit_sha: str | None = None, revision_id: str | None = None,
                                 error_code: str | None = None) -> None:
        with self._connect() as db:
            db.execute("""UPDATE git_sources SET status=?, last_commit_sha=COALESCE(?,last_commit_sha),
                last_revision_id=COALESCE(?,last_revision_id), error_code=?, updated_at=CURRENT_TIMESTAMP
                WHERE user_id=? AND project_id=?""",
                (status, commit_sha, revision_id, error_code, user_id, project_id))

    def cancel_index(self, project_id: str, source_ref: str) -> bool:
        """Cancel an unfinished index job: a queued one is never claimed; a running one stops between batches.

        The revision becomes 'failed' (code ``indexing_cancelled``) so it can be indexed again. A revision that is
        ready stays ready: only the stages that still add to its index stop. True when something was cancelled.
        """
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("UPDATE index_jobs SET state='cancelled',updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=? AND state IN ('queued','running')",
                             (project_id, source_ref)).rowcount
            snapshot = db.execute("""UPDATE snapshots SET state='failed',error_code='indexing_cancelled',updated_at=CURRENT_TIMESTAMP
                WHERE project_id=? AND commit_sha=? AND state IN ('queued','indexing','storing','uploaded','awaiting_deployment')""",
                                  (project_id, source_ref)).rowcount
            stages = self._stop_stages(db, project_id, source_ref, "cancelled")
        return bool(job or snapshot or stages)

    def continue_index(self, project_id: str, source_ref: str) -> bool:
        """Queue the stages of a ready revision that a user stopped, and its embeddings when they were left out for
        want of a model and there is one now. They go on from what they made and saved, and a language server keeps
        the time limit it had left. True when one was queued."""
        # Cohere searches a published generation of its own, which its rebuild makes.
        has_model = settings.embedding_provider not in ("none", "cohere")
        with self._connect() as db:
            return bool(db.execute("""UPDATE index_stages SET state='pending',error=NULL,attempts=0,updated_at=CURRENT_TIMESTAMP
                WHERE project_id=? AND commit_sha=? AND state IN ('partial','skipped') AND error IN ('cancelled',?) AND EXISTS (
                    SELECT 1 FROM snapshots s WHERE s.project_id=index_stages.project_id
                    AND s.commit_sha=index_stages.commit_sha AND s.state='ready')""",
                                   (project_id, source_ref, NO_EMBEDDING_MODEL if has_model else "cancelled")).rowcount)

    def running_jobs(self) -> list[tuple[str, str]]:
        """``(project_id, source_ref)`` of every job or stage marked running (the worker runs one at a time)."""
        with self._connect() as db:
            return [(row[0], row[1]) for row in db.execute(
                """SELECT project_id,commit_sha FROM index_jobs WHERE state='running'
                   UNION SELECT project_id,commit_sha FROM index_stages WHERE state='running'""")]

    def is_cancelled(self, project_id: str, source_ref: str) -> bool:
        with self._connect() as db:
            row = db.execute("SELECT state FROM index_jobs WHERE project_id=? AND commit_sha=?",
                             (project_id, source_ref)).fetchone()
        return bool(row and row["state"] == "cancelled")

    def is_superseded(self, project_id: str, source_ref: str) -> bool:
        with self._connect() as db:
            row = db.execute("SELECT state FROM index_jobs WHERE project_id=? AND commit_sha=?",
                             (project_id, source_ref)).fetchone()
        return bool(row and row["state"] == "superseded")

    def supersede_working_trees(self, project_id: str, keep_ref: str) -> int:
        """Latest wins: every other unfinished working-tree job of the project stops.

        A queued job is never claimed; a running one sees the flag between embedding
        batches and stops. Its revision becomes 'superseded' and retention removes it.
        One that is ready stays usable, and its remaining embeddings are not made.
        """
        validate_source_ref(project_id, keep_ref)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            refs = [row[0] for row in db.execute(
                """SELECT commit_sha FROM index_jobs WHERE project_id=? AND substr(commit_sha, 1, 3)='wt_'
                   AND commit_sha!=? AND state IN ('queued','running')""", (project_id, keep_ref))]
            for ref in refs:
                db.execute("UPDATE index_jobs SET state='superseded',updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=?",
                           (project_id, ref))
                db.execute("""UPDATE snapshots SET state='superseded',updated_at=CURRENT_TIMESTAMP
                    WHERE project_id=? AND commit_sha=? AND state IN ('queued','storing','uploaded')""", (project_id, ref))
            for row in db.execute("""SELECT DISTINCT commit_sha FROM index_stages WHERE project_id=?
                    AND substr(commit_sha, 1, 3)='wt_' AND commit_sha!=?""", (project_id, keep_ref)).fetchall():
                self._stop_stages(db, project_id, row[0], "superseded")
        return len(refs)

    def touch_created(self, project_id: str, source_ref: str) -> None:
        """A working tree that returned to an earlier state becomes the latest again, and its stages go on."""
        with self._connect() as db:
            db.execute("UPDATE snapshots SET created_at=? WHERE project_id=? AND commit_sha=?",
                       (datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f"), project_id, source_ref))
            db.execute("""UPDATE index_stages SET state='pending',error=NULL WHERE project_id=? AND commit_sha=?
                AND state IN ('partial','skipped') AND error='superseded'""", (project_id, source_ref))

    def queue_source_index(self, project_id: str, commit_sha: str) -> bool:
        """Queue a Git or working-tree snapshot without asserting a Runtime deployment exists.

        A revision whose indexing failed is queued again by the next sync, but with a growing pause
        (``retry_delay_minutes``): a failure that repeats cannot be fixed by trying again, and every attempt
        holds the single index worker. A person can still re-index it at once (``queue_reindex``).
        """
        validate_source_ref(project_id, commit_sha)
        with self._connect() as db:
            row = db.execute("SELECT state,error_code,archive_key FROM snapshots WHERE project_id=? AND commit_sha=?",
                             (project_id, commit_sha)).fetchone()
            if not row or not row["archive_key"] or row["state"] in ("ready", "deleting"):
                return False
            if row["state"] == "failed" and row["error_code"] == "snapshot_indexing_failed":
                job = db.execute("""SELECT attempts, (julianday('now') - julianday(updated_at)) * 1440 AS minutes
                    FROM index_jobs WHERE project_id=? AND commit_sha=? AND state='failed'""",
                                 (project_id, commit_sha)).fetchone()
                if job and job["minutes"] < retry_delay_minutes(job["attempts"]):
                    return False
            db.execute("""INSERT INTO index_jobs(project_id,commit_sha,state,source_only)
                VALUES(?,?,'queued',1) ON CONFLICT(project_id,commit_sha) DO UPDATE SET
                state=CASE WHEN index_jobs.state='running' THEN index_jobs.state ELSE 'queued' END,
                source_only=1, updated_at=CURRENT_TIMESTAMP""", (project_id, commit_sha))
            db.execute("""UPDATE snapshots SET state='queued',error_code=NULL,updated_at=CURRENT_TIMESTAMP
                WHERE project_id=? AND commit_sha=? AND state!='ready'""", (project_id, commit_sha))
        return True

    def queue_reindex(self, project_id: str, commit_sha: str) -> str:
        """Queue a rebuild of a Git revision's index: ``queued``, ``busy`` (already indexing) or ``missing``.

        The snapshot leaves ``ready`` until the rebuild finishes, so nothing assesses a half-rebuilt index.
        """
        validate_source_ref(project_id, commit_sha)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state,archive_key,source_kind FROM snapshots WHERE project_id=? AND commit_sha=?",
                             (project_id, commit_sha)).fetchone()
            if not row or not row["archive_key"] or row["source_kind"] != "git" or row["state"] == "deleting":
                return "missing"
            if row["state"] not in ("ready", "failed"):
                return "busy"
            db.execute("""INSERT INTO index_jobs(project_id,commit_sha,state,source_only,reindex)
                VALUES(?,?,'queued',1,1) ON CONFLICT(project_id,commit_sha) DO UPDATE SET
                state='queued', source_only=1, reindex=1, stage='Queued', percent=0, detail=NULL,
                updated_at=CURRENT_TIMESTAMP""", (project_id, commit_sha))
            db.execute("UPDATE snapshots SET state='queued',error_code=NULL,updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=?",
                       (project_id, commit_sha))
        return "queued"

    def set_progress(self, project_id: str, commit_sha: str, stage: str, percent: int, detail: str | None = None) -> None:
        """Where a running index job is, for the progress bar. Best effort: never fails the job."""
        try:
            with self._connect() as db:
                db.execute("UPDATE index_jobs SET stage=?,percent=?,detail=? WHERE project_id=? AND commit_sha=? AND state='running'",
                           (stage, max(0, min(100, int(percent))), detail, project_id, commit_sha))
        except sqlite3.Error:
            pass

    def index_progress(self, project_id: str, commit_sha: str) -> dict:
        with self._connect() as db:
            job = db.execute("SELECT state,stage,percent,detail FROM index_jobs WHERE project_id=? AND commit_sha=?",
                             (project_id, commit_sha)).fetchone()
            snapshot = db.execute("SELECT state, snapshot_key, revision_id FROM snapshots WHERE project_id=? AND commit_sha=?",
                                  (project_id, commit_sha)).fetchone()
        state = snapshot["state"] if snapshot else "missing"
        if state == "ready":
            return {"state": state, "stage": "Indexed", "percent": 100, "detail": None,
                    "stages": self.index_stages(snapshot["revision_id"]).get(snapshot["revision_id"], [])}
        if job and state in ("queued", "indexing"):
            return {"state": state, "stage": job["stage"] or ("Queued" if state == "queued" else "Starting"),
                    "percent": job["percent"] or 0, "detail": job["detail"]}
        if snapshot and state in ("queued", "indexing"):
            # An uploaded archive is indexed by the parse-code thread, which has no job row; its status file has the progress.
            from index.job_status import latest_for_collection
            upload = latest_for_collection(f"snapshot_{snapshot['snapshot_key']}")
            if upload:
                total = int(upload.get("total") or 0)
                indexed = int(upload.get("indexed") or 0)
                percent = min(99, round(indexed * 100 / total)) if total else 0
                if upload.get("status") == "error":
                    return {"state": state, "stage": "Interrupted", "percent": percent, "detail": upload.get("error")}
                return {"state": state, "stage": "Storing chunks", "percent": percent,
                        "detail": f"{indexed:,} / {total:,}" if total else None}
        return {"state": state, "stage": None, "percent": 0, "detail": None}

    def job_reindex(self, project_id: str, commit_sha: str) -> bool:
        with self._connect() as db:
            row = db.execute("SELECT reindex FROM index_jobs WHERE project_id=? AND commit_sha=?", (project_id, commit_sha)).fetchone()
        return bool(row and row["reindex"])

    def ready_revision_for_collection(self, collection: str) -> dict | None:
        """``{project_id, revision_id}`` of the ready revision behind ``snapshot_<key>``; else None."""
        if not collection.startswith("snapshot_"):
            return None
        with self._connect() as db:
            row = db.execute("SELECT project_id, revision_id, state FROM snapshots WHERE snapshot_key=?",
                             (collection.removeprefix("snapshot_"),)).fetchone()
        if row is None or row["state"] != "ready":
            return None
        return {"project_id": row["project_id"], "revision_id": row["revision_id"]}

    def is_ready_collection(self, collection: str) -> bool:
        with self._connect() as db:
            row = db.execute("SELECT state FROM snapshots WHERE snapshot_key=?",
                             (collection.removeprefix("snapshot_"),)).fetchone()
        return row is not None and row["state"] == "ready"

    def transition(self, snapshot: Snapshot, state: str, *, archive_key: str | None = None,
                   error_code: str | None = None) -> None:
        if state not in {"uploaded", "storing", "awaiting_deployment", "indexing", "failed", "ready"}:
            raise ValueError("Invalid snapshot state")
        with self._connect() as db:
            db.execute("""UPDATE snapshots SET state=?, archive_key=COALESCE(?, archive_key),
                error_code=?, updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND commit_sha=? AND state!='deleting'""",
                (state, archive_key, error_code, snapshot.project_id, snapshot.reference))


# The stages of a ready revision: find precise references (SCIP, language servers), then embed the chunks that still
# have no embedding.
REFERENCES = "references"
EMBEDDINGS = "embeddings"
# Why an embeddings stage ended early: the install had no model. It goes on only when a user asks for it.
NO_EMBEDDING_MODEL = "no_embedding_model"
# Why an embeddings stage ended ``partial`` with nothing left to try: the model refused the texts of the other chunks.
REFUSED_BY_MODEL = "refused_by_model"


def describe_stages(stages: list[dict]) -> str:
    """"references; embeddings: 120 of 13,383"; a stage that has not counted its work yet has no numbers."""
    return "; ".join(stage["stage"] + (f": {stage['done']:,} of {stage['total']:,}" if stage["total"] else "")
                     for stage in stages)


def no_revision_reason(registry: SnapshotRegistry, project_id: str) -> str:
    """Why a project has no ready revision to read. An ID without any revision is often a misspelled one."""
    if registry.project_revisions(project_id):
        return "The project has no indexed revision yet. Index the project first."
    return f'No project "{project_id}" has been indexed here. Check the project ID, or index the project first.'


# Pause before the sync queues a failed revision again: the first two failures retry at the next sync, then the
# pause doubles from 10 minutes up to 6 hours.
RETRY_FREE_ATTEMPTS = 2
RETRY_BASE_MINUTES = 10
RETRY_MAX_MINUTES = 360


def retry_delay_minutes(attempts: int) -> int:
    if attempts <= RETRY_FREE_ATTEMPTS:
        return 0
    return min(RETRY_BASE_MINUTES * 2 ** (attempts - RETRY_FREE_ATTEMPTS - 1), RETRY_MAX_MINUTES)


def default_registry() -> SnapshotRegistry:
    root = os.environ.get("TELEMETRY_SNAPSHOT_ROOT") or str(Path(settings.workspace_root).parent / "snapshots")
    return SnapshotRegistry(root)
