"""Shared store of background analysis runs (.archcore/runs/analysis-run-store.spec.md).

Each background feature claims its run here with its own id. The store enforces
concurrency limits and slot pools in one immediate transaction, records
progress, cancel requests and the outcome, and at API startup fails every run
a restart interrupted, calling the handler the run's feature registered so the
feature can fail its own row too.
"""
from __future__ import annotations

import importlib
import logging
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from runs.model import ACTIVE, FINISHED, INTERRUPTED, INTERRUPTED_MESSAGE, RUNNING, STATUSES, TRIGGERS

logger = logging.getLogger(__name__)

# analysis_type -> "module:function" called once at startup with that type's interrupted runs
# (possibly none). The feature fails every row of its own that still reads running: nothing
# can run before startup recovery, and this also covers rows written before the run store
# existed (spec clause 11).
_HANDLERS: dict[str, str | Callable[[list[dict[str, Any]]], Any]] = {
    "regression_check": "regression.store:on_checks_interrupted",
    "regression_replay": "regression.store:on_replays_interrupted",
    "performance": "code_quality.performance:on_runs_interrupted",
}


class RunBusy(RuntimeError):
    """A concurrency limit or the slot pool is full; ``active_run_id`` names a run holding it."""

    def __init__(self, message: str, active_run_id: str | None = None, key: str | None = None):
        super().__init__(message)
        self.active_run_id = active_run_id
        self.key = key


class RunNotFound(LookupError):
    """No run with this id."""


def register_recovery(analysis_type: str, handler: str | Callable[[list[dict[str, Any]]], Any]) -> None:
    """Register what startup recovery calls with the interrupted runs of ``analysis_type``."""
    _HANDLERS[analysis_type] = handler


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _default_path() -> Path:
    from infra.settings import settings

    root = Path(os.environ.get("TELEMETRY_SNAPSHOT_ROOT") or Path(settings.workspace_root).parent / "snapshots")
    root.mkdir(parents=True, exist_ok=True)
    return root / "runs.sqlite"


def _keys(keys: Iterable[str]) -> str:
    return "," + ",".join(keys) + "," if keys else ""


class RunStore:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else _default_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS analysis_runs (
                id TEXT PRIMARY KEY, project_id TEXT, revision_id TEXT, base_revision_id TEXT,
                analysis_type TEXT NOT NULL, trigger TEXT NOT NULL, status TEXT NOT NULL,
                stage TEXT, percent INTEGER, detail TEXT, attempts INTEGER NOT NULL DEFAULT 1,
                error_code TEXT, error TEXT, owner_sub TEXT, concurrency_keys TEXT NOT NULL DEFAULT '',
                slot INTEGER, result_ref TEXT, cancel_requested INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS analysis_runs_project "
                       "ON analysis_runs(project_id, created_at DESC)")
            db.execute("CREATE INDEX IF NOT EXISTS analysis_runs_status ON analysis_runs(status)")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        run = dict(row)
        run["concurrency_keys"] = [key for key in (run["concurrency_keys"] or "").split(",") if key]
        run["cancel_requested"] = bool(run["cancel_requested"])
        return run

    # --- claim (clauses 1–5) --------------------------------------------------------------------------

    def claim(self, run_id: str, analysis_type: str, project_id: str | None, *,
              limits: Sequence[tuple[str, int]] = (), slots: Sequence[int] | None = None,
              revision_id: str | None = None, base_revision_id: str | None = None,
              trigger: str = "manual", owner_sub: str | None = None, detail: str | None = None) -> dict[str, Any]:
        """Insert a running run, checking every limit (and taking a slot) in one transaction."""
        if trigger not in TRIGGERS:
            raise ValueError(f"Unknown trigger {trigger}.")
        if any("," in key or not key for key, _ in limits):
            raise ValueError("Concurrency keys must be non-empty and contain no commas.")
        now = _now()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for key, limit in limits:
                active = db.execute(
                    "SELECT id FROM analysis_runs WHERE status IN (?, ?) AND instr(concurrency_keys, ?) > 0 "
                    "ORDER BY created_at", (*ACTIVE, f",{key},")).fetchall()
                if len(active) >= limit:
                    raise RunBusy(f"The limit for {key} is reached.", active[0]["id"], key)
            slot = None
            if slots is not None:
                held = {row["slot"] for row in db.execute(
                    "SELECT slot FROM analysis_runs WHERE status IN (?, ?) AND analysis_type=? AND slot IS NOT NULL",
                    (*ACTIVE, analysis_type))}
                slot = next((value for value in slots if value not in held), None)
                if slot is None:
                    raise RunBusy(f"Every {analysis_type} slot is in use.")
            try:
                db.execute(
                    "INSERT INTO analysis_runs (id, project_id, revision_id, base_revision_id, analysis_type, trigger, "
                    "status, detail, owner_sub, concurrency_keys, slot, created_at, started_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (run_id, project_id, revision_id, base_revision_id, analysis_type, trigger, RUNNING, detail,
                     owner_sub, _keys(key for key, _ in limits), slot, now, now))
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"Run {run_id} already exists.") from exc
        return self.get(run_id)

    # --- lifecycle (clauses 6–9) ----------------------------------------------------------------------

    def progress(self, run_id: str, *, stage: str | None = None, percent: int | None = None,
                 detail: str | None = None) -> bool:
        with self._connect() as db:
            return db.execute(
                "UPDATE analysis_runs SET stage=COALESCE(?, stage), percent=COALESCE(?, percent), "
                "detail=COALESCE(?, detail) WHERE id=? AND status=?",
                (stage, None if percent is None else max(0, min(100, int(percent))), detail, run_id, RUNNING),
            ).rowcount > 0

    def finish(self, run_id: str, status: str, *, error: str | None = None, error_code: str | None = None,
               result_ref: str | None = None) -> bool:
        """Record the outcome once; a later finish of a finished run is ignored (clause 8)."""
        if status not in FINISHED:
            raise ValueError(f"A run finishes as one of {FINISHED}, not {status}.")
        with self._connect() as db:
            return db.execute(
                "UPDATE analysis_runs SET status=?, error=?, error_code=?, result_ref=COALESCE(?, result_ref), "
                "finished_at=? WHERE id=? AND status IN (?, ?)",
                (status, (error or None) and error[:500], error_code, result_ref, _now(), run_id, *ACTIVE),
            ).rowcount > 0

    def request_cancel(self, run_id: str) -> bool:
        with self._connect() as db:
            return db.execute("UPDATE analysis_runs SET cancel_requested=1 WHERE id=? AND status IN (?, ?)",
                              (run_id, *ACTIVE)).rowcount > 0

    def is_cancel_requested(self, run_id: str) -> bool:
        with self._connect() as db:
            row = db.execute("SELECT cancel_requested FROM analysis_runs WHERE id=?", (run_id,)).fetchone()
        return bool(row and row["cancel_requested"])

    # --- reads (clause 12) ----------------------------------------------------------------------------

    def get(self, run_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM analysis_runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise RunNotFound(f"Run {run_id} does not exist.")
        return self._row(row)

    def find(self, run_id: str) -> dict[str, Any] | None:
        try:
            return self.get(run_id)
        except RunNotFound:
            return None

    def list(self, *, project_id: str | None = None, analysis_type: str | None = None,
             status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if status is not None and status not in STATUSES:
            raise ValueError(f"Unknown status {status}.")
        sql, params = "SELECT * FROM analysis_runs WHERE 1=1", []
        for column, value in (("project_id", project_id), ("analysis_type", analysis_type), ("status", status)):
            if value is not None:
                sql += f" AND {column}=?"
                params.append(value)
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        with self._connect() as db:
            rows = db.execute(sql, (*params, max(1, min(int(limit), 200)))).fetchall()
        return [self._row(row) for row in rows]

    # --- restart recovery (clauses 10–11, F1) ---------------------------------------------------------

    def recover_interrupted(self) -> list[str]:
        """Fail every queued or running run, then call each registered feature handler once."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT * FROM analysis_runs WHERE status IN (?, ?)", ACTIVE).fetchall()
            db.execute("UPDATE analysis_runs SET status='failed', error_code=?, error=?, finished_at=? "
                       "WHERE status IN (?, ?)", (INTERRUPTED, INTERRUPTED_MESSAGE, _now(), *ACTIVE))
        failed = [self._row(row) for row in rows]
        for run in failed:
            run.update(status="failed", error_code=INTERRUPTED, error=INTERRUPTED_MESSAGE)
        for analysis_type, handler in list(_HANDLERS.items()):
            try:
                _resolve(handler)([run for run in failed if run["analysis_type"] == analysis_type])
            except Exception:  # noqa: BLE001 — one feature's handler never stops the others (F1)
                logger.warning("run_recovery_handler_failed type=%s", analysis_type, exc_info=True)
        return [run["id"] for run in failed]


def _resolve(handler: str | Callable[[list[dict[str, Any]]], Any]) -> Callable[[list[dict[str, Any]]], Any]:
    if callable(handler):
        return handler
    module, _, name = handler.partition(":")
    return getattr(importlib.import_module(module), name)


def default_store() -> RunStore:
    """The store at the configured snapshot root (opened per call, like the feature stores)."""
    return RunStore()
