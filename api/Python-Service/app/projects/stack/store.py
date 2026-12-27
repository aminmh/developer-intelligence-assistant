"""Stored stack decisions, AI-found routes and requests, and what operators chose: the stack and what is live. Each is
kept under its project, so it goes with the project."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_DECISIONS = 20                # per project; an old branch is asked again
MAX_EXTRACTS = 400


class StackStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS stack_decisions (project_id TEXT NOT NULL, digest TEXT NOT NULL, applications TEXT NOT NULL, "
                       "model TEXT, created_at TEXT NOT NULL, PRIMARY KEY(project_id, digest))")
            db.execute("CREATE TABLE IF NOT EXISTS stack_choices (project_id TEXT PRIMARY KEY, applications TEXT NOT NULL, user_id TEXT, "
                       "created_at TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS stack_extracts (project_id TEXT NOT NULL, digest TEXT NOT NULL, items TEXT NOT NULL, "
                       "created_at TEXT NOT NULL, PRIMARY KEY(project_id, digest))")

            db.execute("CREATE TABLE IF NOT EXISTS live_choices (project_id TEXT PRIMARY KEY, branch TEXT, environment TEXT, user_id TEXT, "
                       "created_at TEXT NOT NULL)")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def _put(self, table: str, column: str, project_id: str, digest: str, value: Any, limit: int, **extra: Any) -> None:
        names = ["project_id", "digest", column, "created_at", *extra]
        with self._connect() as db:
            db.execute(f"INSERT OR REPLACE INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
                       (project_id, digest, json.dumps(value), datetime.now(timezone.utc).isoformat(), *extra.values()))
            db.execute(f"DELETE FROM {table} WHERE project_id=? AND digest NOT IN (SELECT digest FROM {table} WHERE project_id=? "
                       "ORDER BY created_at DESC LIMIT ?)", (project_id, project_id, limit))

    @staticmethod
    def _decision(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return {**dict(row), "applications": json.loads(row["applications"])} if row else None

    def decision(self, project_id: str, digest: str) -> dict[str, Any] | None:
        with self._connect() as db:
            return self._decision(db.execute("SELECT * FROM stack_decisions WHERE project_id=? AND digest=?", (project_id, digest)).fetchone())

    def newest_decision(self, project_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            return self._decision(db.execute("SELECT * FROM stack_decisions WHERE project_id=? ORDER BY created_at DESC LIMIT 1",
                                             (project_id,)).fetchone())

    def save_decision(self, project_id: str, digest: str, applications: list[dict[str, Any]], model: str) -> None:
        self._put("stack_decisions", "applications", project_id, digest, applications, MAX_DECISIONS, model=model)

    def choice(self, project_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            return self._decision(db.execute("SELECT * FROM stack_choices WHERE project_id=?", (project_id,)).fetchone())

    def choose(self, project_id: str, applications: list[dict[str, Any]] | None, user: str | None = None) -> None:
        """An operator's choice, or None to go back to the detected stack."""
        with self._connect() as db:
            if applications is None:
                db.execute("DELETE FROM stack_choices WHERE project_id=?", (project_id,))
            else:
                db.execute("INSERT OR REPLACE INTO stack_choices VALUES (?, ?, ?, ?)",
                           (project_id, json.dumps(applications), user, datetime.now(timezone.utc).isoformat()))

    def live_choice(self, project_id: str) -> dict[str, Any] | None:
        """``branch`` and ``environment`` an operator named as live; at least one is set."""
        with self._connect() as db:
            row = db.execute("SELECT * FROM live_choices WHERE project_id=?", (project_id,)).fetchone()
        return dict(row) if row else None

    def choose_live(self, project_id: str, branch: str | None, environment: str | None, user: str | None = None) -> None:
        with self._connect() as db:
            if not branch and not environment:
                db.execute("DELETE FROM live_choices WHERE project_id=?", (project_id,))
            else:
                db.execute("INSERT OR REPLACE INTO live_choices VALUES (?, ?, ?, ?, ?)",
                           (project_id, branch, environment, user, datetime.now(timezone.utc).isoformat()))

    def extract(self, project_id: str, digest: str) -> Any:
        with self._connect() as db:
            row = db.execute("SELECT items FROM stack_extracts WHERE project_id=? AND digest=?", (project_id, digest)).fetchone()
        return json.loads(row["items"]) if row else None

    def save_extract(self, project_id: str, digest: str, items: Any) -> None:
        self._put("stack_extracts", "items", project_id, digest, items, MAX_EXTRACTS)


def default_store() -> StackStore:
    from telemetry.registry import default_registry

    return StackStore(Path(default_registry().root) / "stack.sqlite")
