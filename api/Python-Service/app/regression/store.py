"""SQLite store for regression checks: one row per check holding its state and report."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from regression.model import STATES, new_report
from runs.model import REGRESSION_REPLAY, SUCCEEDED
from runs.store import RunBusy, RunStore

REPLAY_USER_MARK_LIMIT = 1000


_INTERRUPTED = "The API restarted before this finished. Run it again."


def on_checks_interrupted(_runs: list[dict[str, Any]]) -> int:
    """Startup recovery handler (.archcore/runs/analysis-run-store.spec.md clauses 11–12)."""
    return RegressionStore().fail_interrupted_checks()


def on_replays_interrupted(_runs: list[dict[str, Any]]) -> int:
    """Startup recovery handler (.archcore/runs/analysis-run-store.spec.md clauses 11–12)."""
    return RegressionStore().fail_interrupted_replays()


class CheckNotFound(LookupError):
    """No check with this id exists for the project."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _default_path() -> Path:
    from infra.settings import settings

    root = Path(os.environ.get("TELEMETRY_SNAPSHOT_ROOT") or Path(settings.workspace_root).parent / "snapshots")
    root.mkdir(parents=True, exist_ok=True)
    return root / "regression.sqlite"


class RegressionStore:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else _default_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Lifecycle (claims, limits, restart recovery) lives in the shared run store next to
        # this database (.archcore/runs/analysis-run-store.spec.md).
        self.run_store = RunStore(self.path.with_name("runs.sqlite"))
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS regression_checks (
                check_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, base_revision_id TEXT NOT NULL,
                candidate_revision_id TEXT NOT NULL, created_by TEXT, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, state TEXT NOT NULL, error TEXT, report_json TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS regression_checks_project "
                       "ON regression_checks(project_id, created_at DESC)")
            db.execute("""CREATE TABLE IF NOT EXISTS regression_probes (
                check_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, probes_json TEXT NOT NULL,
                settings_json TEXT NOT NULL DEFAULT '{}', updated_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS regression_runs (
                run_id TEXT PRIMARY KEY, check_id TEXT NOT NULL, project_id TEXT NOT NULL, kind TEXT NOT NULL,
                target_id TEXT NOT NULL, state TEXT NOT NULL, created_at TEXT NOT NULL, finished_at TEXT,
                error TEXT, summary_json TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS regression_runs_check ON regression_runs(check_id, created_at DESC)")
            # Agent verifications store only their inputs; the verdict is computed on every read
            # (@.archcore/regression/agent-change-verification.spec.md clause 19).
            db.execute("""CREATE TABLE IF NOT EXISTS regression_verifications (
                verification_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, check_id TEXT NOT NULL,
                base_revision_id TEXT NOT NULL, candidate_revision_id TEXT NOT NULL, intent_json TEXT NOT NULL,
                created_by TEXT, created_at TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS regression_verifications_project "
                       "ON regression_verifications(project_id, created_at DESC)")
            db.execute("""CREATE TABLE IF NOT EXISTS regression_predictions (
                prediction_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, revision_id TEXT NOT NULL,
                prediction_json TEXT NOT NULL, created_by TEXT, created_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS regression_test_results (
                upload_id TEXT PRIMARY KEY, verification_id TEXT NOT NULL, project_id TEXT NOT NULL,
                candidate_json TEXT NOT NULL, results_json TEXT NOT NULL, uploaded_by TEXT, uploaded_at TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS regression_test_results_verification "
                       "ON regression_test_results(verification_id, uploaded_at DESC)")
            # Upgrade baselines: one per project and base revision, reused by every later check
            # (@.archcore/regression/replay-baselines-are-saved-per-base-revision.adr.md).
            db.execute("""CREATE TABLE IF NOT EXISTS regression_baselines (
                baseline_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, revision_id TEXT NOT NULL,
                packages_json TEXT NOT NULL, routes_json TEXT NOT NULL, signals_json TEXT NOT NULL,
                created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                UNIQUE (project_id, revision_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS regression_boundary_rules (
                project_id TEXT PRIMARY KEY, rules_json TEXT NOT NULL, updated_by TEXT, updated_at TEXT NOT NULL)""")
            # Reports a developer uploads from their own test run (legacy-test-bootstrapper.spec.md, clauses 12-18):
            # parsed summaries only, never the raw file.
            db.execute("""CREATE TABLE IF NOT EXISTS regression_reports (
                report_id TEXT PRIMARY KEY, check_id TEXT NOT NULL, project_id TEXT NOT NULL, kind TEXT NOT NULL,
                role TEXT NOT NULL, label TEXT, created_by TEXT, created_at TEXT NOT NULL, summary_json TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS regression_reports_check ON regression_reports(check_id, created_at)")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        return {"check_id": row["check_id"], "project_id": row["project_id"],
                "base_revision_id": row["base_revision_id"], "candidate_revision_id": row["candidate_revision_id"],
                "created_by": row["created_by"], "created_at": row["created_at"], "updated_at": row["updated_at"],
                "state": row["state"], "error": row["error"], "report": json.loads(row["report_json"])}

    # --- agent verifications ----------------------------------------------------------------------------

    def create_verification(self, project_id: str, check_id: str, base_revision_id: str,
                            candidate_revision_id: str, intent: dict[str, Any],
                            created_by: str | None = None) -> dict[str, Any]:
        verification_id = "ver_" + uuid4().hex
        with self._connect() as db:
            db.execute("""INSERT INTO regression_verifications (verification_id, project_id, check_id,
                base_revision_id, candidate_revision_id, intent_json, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                       (verification_id, project_id, check_id, base_revision_id, candidate_revision_id,
                        json.dumps(intent, sort_keys=True), created_by, _now()))
        return self.get_verification(project_id, verification_id)

    def get_verification(self, project_id: str, verification_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM regression_verifications WHERE verification_id=? AND project_id=?",
                             (verification_id, project_id)).fetchone()
        if row is None:
            raise CheckNotFound(f"Verification {verification_id} does not exist for the project.")
        return {key: row[key] for key in ("verification_id", "project_id", "check_id", "base_revision_id",
                                          "candidate_revision_id", "created_by", "created_at")} | {
            "intent": json.loads(row["intent_json"])}

    def list_verifications(self, project_id: str, *, since: str | None = None, until: str | None = None,
                           created_by: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        """The project's verifications, oldest first, optionally in a time range or by one creator."""
        sql, params = "SELECT verification_id FROM regression_verifications WHERE project_id=?", [project_id]
        for clause, value in (("created_at > ?", since), ("created_at <= ?", until), ("created_by = ?", created_by)):
            if value:
                sql, params = f"{sql} AND {clause}", [*params, value]
        with self._connect() as db:
            ids = [row[0] for row in db.execute(f"{sql} ORDER BY created_at, rowid LIMIT ?", [*params, max(1, limit)])]
        return [self.get_verification(project_id, verification_id) for verification_id in ids]

    def create(self, project_id: str, base_revision_id: str, candidate_revision_id: str,
               created_by: str | None = None, check_id: str | None = None) -> dict[str, Any]:
        check_id = check_id or "rc_" + uuid4().hex
        now = _now()
        report = new_report(check_id, project_id, base_revision_id, candidate_revision_id)
        with self._connect() as db:
            db.execute("""INSERT INTO regression_checks (check_id, project_id, base_revision_id,
                candidate_revision_id, created_by, created_at, updated_at, state, error, report_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', NULL, ?)""",
                       (check_id, project_id, base_revision_id, candidate_revision_id, created_by, now, now,
                        json.dumps(report)))
        return self.get(project_id, check_id)

    def get(self, project_id: str, check_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM regression_checks WHERE check_id=? AND project_id=?",
                             (check_id, project_id)).fetchone()
        if row is None:
            raise CheckNotFound(f"Regression check {check_id} does not exist for the project.")
        return self._row(row)

    # --- impact predictions and uploaded test results --------------------------------------------------

    def create_prediction(self, project_id: str, revision_id: str, prediction: dict[str, Any],
                          created_by: str | None = None) -> dict[str, Any]:
        prediction_id = "prd_" + uuid4().hex
        with self._connect() as db:
            db.execute("""INSERT INTO regression_predictions (prediction_id, project_id, revision_id, prediction_json,
                created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)""",
                       (prediction_id, project_id, revision_id, json.dumps(prediction), created_by, _now()))
        return self.get_prediction(project_id, prediction_id)

    def get_prediction(self, project_id: str, prediction_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM regression_predictions WHERE prediction_id=? AND project_id=?",
                             (prediction_id, project_id)).fetchone()
        if row is None:
            return None
        return {"prediction_id": row["prediction_id"], "project_id": row["project_id"],
                "revision_id": row["revision_id"], "created_by": row["created_by"], "created_at": row["created_at"],
                **json.loads(row["prediction_json"])}

    def add_test_results(self, project_id: str, verification_id: str, candidate: dict[str, Any],
                         results: dict[str, Any], uploaded_by: str | None) -> dict[str, Any]:
        upload_id = "tr_" + uuid4().hex
        uploaded_at = _now()
        with self._connect() as db:
            db.execute("""INSERT INTO regression_test_results (upload_id, verification_id, project_id, candidate_json,
                results_json, uploaded_by, uploaded_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                       (upload_id, verification_id, project_id, json.dumps(candidate), json.dumps(results),
                        uploaded_by, uploaded_at))
        return {"upload_id": upload_id, "uploaded_by": uploaded_by, "uploaded_at": uploaded_at,
                "candidate": candidate, **results}

    def latest_test_results(self, project_id: str, verification_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("""SELECT * FROM regression_test_results WHERE verification_id=? AND project_id=?
                                ORDER BY uploaded_at DESC LIMIT 1""", (verification_id, project_id)).fetchone()
        if row is None:
            return None
        return {"upload_id": row["upload_id"], "uploaded_by": row["uploaded_by"], "uploaded_at": row["uploaded_at"],
                "candidate": json.loads(row["candidate_json"]), **json.loads(row["results_json"])}

    # --- boundary rules (@.archcore/regression/dependency-and-boundary-diff.spec.md) ---------------------

    def boundary_rules(self, project_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM regression_boundary_rules WHERE project_id=?", (project_id,)).fetchone()
        if row is None:
            return {"project_id": project_id, "rules": [], "updated_by": None, "updated_at": None}
        return {"project_id": project_id, "rules": json.loads(row["rules_json"]), "updated_by": row["updated_by"],
                "updated_at": row["updated_at"]}

    def put_boundary_rules(self, project_id: str, rules: Any, updated_by: str | None) -> dict[str, Any]:
        """Validate and store a project's rules; changed rules get a new version (clause 13)."""
        from regression.boundaries import validate

        validated = validate(rules, self.boundary_rules(project_id)["rules"])
        with self._connect() as db:
            db.execute("""INSERT INTO regression_boundary_rules (project_id, rules_json, updated_by, updated_at)
                VALUES (?, ?, ?, ?) ON CONFLICT(project_id) DO UPDATE SET rules_json=excluded.rules_json,
                updated_by=excluded.updated_by, updated_at=excluded.updated_at""",
                       (project_id, json.dumps(validated), updated_by, _now()))
        return self.boundary_rules(project_id)

    # --- upgrade baselines (@.archcore/regression/upgrade-baseline.spec.md) -------------------------------

    @staticmethod
    def _baseline(row: sqlite3.Row) -> dict[str, Any]:
        return {"baseline_id": row["baseline_id"], "project_id": row["project_id"], "revision_id": row["revision_id"],
                "packages": json.loads(row["packages_json"]), "routes": json.loads(row["routes_json"]),
                "signals": json.loads(row["signals_json"]), "created_by": row["created_by"],
                "created_at": row["created_at"], "updated_at": row["updated_at"]}

    def put_baseline(self, project_id: str, revision_id: str, packages: list[str], routes: list[dict[str, Any]],
                     signals: dict[str, Any], created_by: str | None) -> dict[str, Any]:
        """Create the revision's baseline, or re-rank the existing one under the same id."""
        now = _now()
        with self._connect() as db:
            db.execute("""INSERT INTO regression_baselines (baseline_id, project_id, revision_id, packages_json,
                routes_json, signals_json, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, revision_id) DO UPDATE SET packages_json=excluded.packages_json,
                routes_json=excluded.routes_json, signals_json=excluded.signals_json, updated_at=excluded.updated_at""",
                       ("bl_" + uuid4().hex, project_id, revision_id, json.dumps(packages), json.dumps(routes),
                        json.dumps(signals), created_by, now, now))
            row = db.execute("SELECT * FROM regression_baselines WHERE project_id=? AND revision_id=?",
                             (project_id, revision_id)).fetchone()
        return self._baseline(row)

    def get_baseline(self, project_id: str, baseline_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM regression_baselines WHERE baseline_id=? AND project_id=?",
                             (baseline_id, project_id)).fetchone()
        if row is None:
            raise CheckNotFound(f"Baseline {baseline_id} does not exist for the project.")
        return self._baseline(row)

    def baseline_for(self, project_id: str, revision_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM regression_baselines WHERE project_id=? AND revision_id=?",
                             (project_id, revision_id)).fetchone()
        return self._baseline(row) if row else None

    def list_baselines(self, project_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM regression_baselines WHERE project_id=? ORDER BY updated_at DESC LIMIT ?",
                              (project_id, max(1, min(limit, 200)))).fetchall()
        return [self._baseline(row) for row in rows]

    def save_baseline_routes(self, project_id: str, baseline_id: str, routes: list[dict[str, Any]]) -> dict[str, Any]:
        with self._connect() as db:
            db.execute("UPDATE regression_baselines SET routes_json=?, updated_at=? WHERE baseline_id=? AND project_id=?",
                       (json.dumps(routes), _now(), baseline_id, project_id))
        return self.get_baseline(project_id, baseline_id)

    def require_owner(self, project_id: str, owner_id: str) -> None:
        """Probes, settings, runs and recordings belong to a check or to a saved baseline (``bl_`` ids)."""
        if isinstance(owner_id, str) and owner_id.startswith("bl_"):
            self.get_baseline(project_id, owner_id)
        else:
            self.get(project_id, owner_id)

    def delete_runs_except(self, project_id: str, owner_id: str, keep_run_id: str) -> list[str]:
        """Drop every finished run of the owner but one; returns the dropped run ids (clause 12)."""
        with self._connect() as db:
            rows = db.execute("SELECT run_id FROM regression_runs WHERE check_id=? AND project_id=? AND run_id!=? "
                              "AND state!='running'", (owner_id, project_id, keep_run_id)).fetchall()
            ids = [row["run_id"] for row in rows]
            db.executemany("DELETE FROM regression_runs WHERE run_id=? AND project_id=?", [(i, project_id) for i in ids])
        return ids

    def find_pair(self, project_id: str, base_revision_id: str, candidate_revision_id: str) -> dict[str, Any] | None:
        """The pair's newest finished check, else its pending or running one; reads one report only."""
        with self._connect() as db:
            row = db.execute(
                """SELECT check_id FROM regression_checks WHERE project_id=? AND base_revision_id=?
                   AND candidate_revision_id=? AND state IN ('done', 'pending', 'running')
                   ORDER BY state='done' DESC, created_at DESC LIMIT 1""",
                (project_id, base_revision_id, candidate_revision_id)).fetchone()
        return self.get(project_id, row["check_id"]) if row else None

    def list(self, project_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM regression_checks WHERE project_id=? ORDER BY created_at DESC LIMIT ?",
                              (project_id, max(1, min(limit, 200)))).fetchall()
        return [self._row(row) for row in rows]

    def save(self, project_id: str, check_id: str, *, state: str, report: dict[str, Any] | None = None,
             error: str | None = None) -> dict[str, Any]:
        if state not in STATES:
            raise ValueError(f"Unknown state {state}.")
        current = self.get(project_id, check_id)
        with self._connect() as db:
            db.execute("UPDATE regression_checks SET state=?, error=?, report_json=?, updated_at=? "
                       "WHERE check_id=? AND project_id=?",
                       (state, error, json.dumps(report if report is not None else current["report"]), _now(),
                        check_id, project_id))
        if state in ("done", "failed"):  # a no-op for a check whose run already finished
            self.run_store.finish(check_id, SUCCEEDED if state == "done" else "failed", error=error)
        return self.get(project_id, check_id)

    def fail_interrupted_checks(self) -> int:
        """Checks left pending or running by a stopped API can never finish; mark them failed."""
        with self._connect() as db:
            return db.execute("UPDATE regression_checks SET state='failed', error=?, updated_at=? "
                              "WHERE state IN ('pending', 'running')", (_INTERRUPTED, _now())).rowcount

    def fail_interrupted_replays(self) -> int:
        """Replay runs left running by a stopped API can never finish; mark them failed."""
        with self._connect() as db:
            return db.execute("UPDATE regression_runs SET state='failed', error=?, finished_at=? WHERE state='running'",
                              (_INTERRUPTED, _now())).rowcount

    def fail_interrupted(self) -> int:
        return self.fail_interrupted_replays() + self.fail_interrupted_checks()

    # --- probes (clause 12) ----------------------------------------------------------------------------

    def set_probes(self, project_id: str, check_id: str, probes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.require_owner(project_id, check_id)
        with self._connect() as db:
            db.execute("INSERT INTO regression_probes (check_id, project_id, probes_json, updated_at) VALUES (?, ?, ?, ?) "
                       "ON CONFLICT(check_id) DO UPDATE SET probes_json=excluded.probes_json, updated_at=excluded.updated_at",
                       (check_id, project_id, json.dumps(probes), _now()))
        return probes

    def set_settings(self, project_id: str, check_id: str, settings: dict[str, Any]) -> dict[str, Any]:
        """Replay settings of a check or baseline: targets, disposable flag, reset path, ignore rules."""
        self.require_owner(project_id, check_id)
        with self._connect() as db:
            db.execute("INSERT INTO regression_probes (check_id, project_id, probes_json, settings_json, updated_at) "
                       "VALUES (?, ?, '[]', ?, ?) ON CONFLICT(check_id) DO UPDATE SET "
                       "settings_json=excluded.settings_json, updated_at=excluded.updated_at",
                       (check_id, project_id, json.dumps(settings), _now()))
        return settings

    def get_settings(self, project_id: str, check_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT settings_json FROM regression_probes WHERE check_id=? AND project_id=?",
                             (check_id, project_id)).fetchone()
        return json.loads(row["settings_json"]) if row else {}

    def get_probes(self, project_id: str, check_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            row = db.execute("SELECT probes_json FROM regression_probes WHERE check_id=? AND project_id=?",
                             (check_id, project_id)).fetchone()
        return json.loads(row["probes_json"]) if row else []

    # --- replay runs -----------------------------------------------------------------------------------

    @staticmethod
    def _run(row: sqlite3.Row) -> dict[str, Any]:
        return {key: row[key] for key in ("run_id", "check_id", "project_id", "kind", "target_id", "state",
                                          "created_at", "finished_at", "error")} | {
            "summary": json.loads(row["summary_json"])}

    def claim_run(self, project_id: str, check_id: str, kind: str, target_id: str,
                  user_id: str | None = None) -> dict[str, Any]:
        """Register a running replay; one per project at a time (RuntimeError names the active run).

        With ``user_id`` the run also carries the user's replay key, so an assessment with live checks
        cannot start while this user's replay runs (live-target-evidence spec clause 5). The key's own
        limit is high: it marks the run without changing how many replays a user may run.
        """
        if kind not in ("baseline", "candidate"):
            raise ValueError("kind must be baseline or candidate.")
        self.require_owner(project_id, check_id)
        run_id = str(uuid4())  # UUID-shaped: the collector keeps only such benchmark ids on spans
        limits = [(f"regression:replay:{project_id}", 1)]
        if user_id:
            from code_quality.performance import replay_user_key

            limits.append((replay_user_key(user_id), REPLAY_USER_MARK_LIMIT))
        try:
            self.run_store.claim(run_id, REGRESSION_REPLAY, project_id, limits=limits,
                            detail=f"{kind} replay of {check_id}")
        except RunBusy as exc:
            raise RuntimeError(exc.active_run_id or "") from exc
        with self._connect() as db:
            db.execute("INSERT INTO regression_runs (run_id, check_id, project_id, kind, target_id, state, created_at, "
                       "finished_at, error, summary_json) VALUES (?, ?, ?, ?, ?, 'running', ?, NULL, NULL, '{}')",
                       (run_id, check_id, project_id, kind, target_id, _now()))
        return self.get_run(project_id, run_id)

    def finish_run(self, project_id: str, run_id: str, state: str, summary: dict[str, Any] | None = None,
                   error: str | None = None) -> dict[str, Any]:
        if state not in ("completed", "failed"):
            raise ValueError("state must be completed or failed.")
        with self._connect() as db:
            db.execute("UPDATE regression_runs SET state=?, finished_at=?, error=?, summary_json=? "
                       "WHERE run_id=? AND project_id=?",
                       (state, _now(), error, json.dumps(summary or {}), run_id, project_id))
        self.run_store.finish(run_id, SUCCEEDED if state == "completed" else "failed", error=error)
        return self.get_run(project_id, run_id)

    def get_run(self, project_id: str, run_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM regression_runs WHERE run_id=? AND project_id=?",
                             (run_id, project_id)).fetchone()
        if row is None:
            raise CheckNotFound(f"Replay run {run_id} does not exist for the project.")
        return self._run(row)

    def runs(self, project_id: str, check_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM regression_runs WHERE check_id=? AND project_id=? ORDER BY created_at DESC",
                              (check_id, project_id)).fetchall()
        return [self._run(row) for row in rows]

    def latest_run(self, project_id: str, check_id: str, kind: str) -> dict[str, Any] | None:
        return next((run for run in self.runs(project_id, check_id)
                     if run["kind"] == kind and run["state"] == "completed"), None)

    def delete(self, project_id: str, check_id: str) -> None:
        with self._connect() as db:
            deleted = db.execute("DELETE FROM regression_checks WHERE check_id=? AND project_id=?",
                                 (check_id, project_id)).rowcount
            db.execute("DELETE FROM regression_probes WHERE check_id=? AND project_id=?", (check_id, project_id))
            db.execute("DELETE FROM regression_runs WHERE check_id=? AND project_id=?", (check_id, project_id))
            db.execute("DELETE FROM regression_reports WHERE check_id=? AND project_id=?", (check_id, project_id))
        if not deleted:
            raise CheckNotFound(f"Regression check {check_id} does not exist for the project.")

    # --- uploaded reports (bootstrap.verify) -------------------------------------------------------------

    MAX_REPORTS_PER_CHECK = 50

    def add_report(self, project_id: str, check_id: str, kind: str, role: str, summary: dict[str, Any], *,
                   label: str | None = None, created_by: str | None = None) -> dict[str, Any]:
        import uuid

        self.get(project_id, check_id)  # raises CheckNotFound
        report_id = "rr_" + uuid.uuid4().hex[:16]
        with self._connect() as db:
            count = db.execute("SELECT COUNT(*) FROM regression_reports WHERE check_id=? AND project_id=?",
                               (check_id, project_id)).fetchone()[0]
            if count >= self.MAX_REPORTS_PER_CHECK:
                raise ValueError(f"A check keeps at most {self.MAX_REPORTS_PER_CHECK} reports; delete old ones first.")
            db.execute("INSERT INTO regression_reports VALUES (?,?,?,?,?,?,?,?,?)",
                       (report_id, check_id, project_id, kind, role, label, created_by, _now(),
                        json.dumps(summary, separators=(",", ":"))))
        return self.report(project_id, check_id, report_id)

    @staticmethod
    def _report(row: sqlite3.Row, with_summary: bool = True) -> dict[str, Any]:
        item = {key: row[key] for key in ("report_id", "check_id", "kind", "role", "label", "created_by", "created_at")}
        if with_summary:
            item["summary"] = json.loads(row["summary_json"])
        return item

    def report(self, project_id: str, check_id: str, report_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM regression_reports WHERE report_id=? AND check_id=? AND project_id=?",
                             (report_id, check_id, project_id)).fetchone()
        if row is None:
            raise CheckNotFound(f"Report {report_id} does not exist for the check.")
        return self._report(row)

    def reports(self, project_id: str, check_id: str, *, with_summary: bool = True) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM regression_reports WHERE check_id=? AND project_id=? ORDER BY created_at",
                              (check_id, project_id)).fetchall()
        return [self._report(row, with_summary) for row in rows]

    def delete_report(self, project_id: str, check_id: str, report_id: str) -> None:
        with self._connect() as db:
            deleted = db.execute("DELETE FROM regression_reports WHERE report_id=? AND check_id=? AND project_id=?",
                                 (report_id, check_id, project_id)).rowcount
        if not deleted:
            raise CheckNotFound(f"Report {report_id} does not exist for the check.")
