"""SQLite store for data checks, their runs, and the environments they may run in.

Every table has a ``project_id`` and every read and write takes one, so a check is reachable only through its own
project and project deletion needs no parent lookup. The only row values here are the earliest and latest time of a
run's bad rows (.archcore/data-repair/data-checks-and-repair.spec.md, clause 29).
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

from .model import Check, parse_check

ORIGINS = ("database", "data_library", "drafted_by_ai", "manual")
STATUSES = ("draft", "confirmed", "dismissed")
TABLES = ("data_checks", "data_check_runs", "data_check_environments", "data_repairs")
CAUSES = ("fixed", "not_fixed", "unknown")

_COUNTS = ("rows_checked", "bad_rows", "missing_parents", "soft_deleted_parents")
_TIMES = ("earliest", "latest")
_SOURCE = ("environment", "host_id", "container_id", "image_id", "engine", "engine_version", "database", "ran_at")


class Conflict(ValueError):
    """The check is no longer in the state the caller acted on."""


def store_path() -> Path:
    from data_admin.paths import sqlite_files

    return sqlite_files()["data_checks"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DataCheckStore:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else store_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS data_checks (
                check_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, revision_id TEXT NOT NULL,
                version INTEGER NOT NULL, digest TEXT NOT NULL, namespace TEXT NOT NULL, table_name TEXT NOT NULL,
                definition_json TEXT NOT NULL, origin TEXT NOT NULL, source_references_json TEXT NOT NULL,
                rule_document_id TEXT, status TEXT NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL,
                updated_by TEXT NOT NULL, updated_at TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS data_checks_table ON data_checks(project_id, namespace, table_name)")
            db.execute("""CREATE TABLE IF NOT EXISTS data_check_runs (
                run_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, check_id TEXT NOT NULL,
                check_version INTEGER NOT NULL, receipt TEXT NOT NULL UNIQUE,
                rows_checked INTEGER NOT NULL, bad_rows INTEGER NOT NULL, missing_parents INTEGER,
                soft_deleted_parents INTEGER, earliest TEXT, latest TEXT, environment TEXT NOT NULL,
                host_id TEXT NOT NULL, container_id TEXT NOT NULL, image_id TEXT NOT NULL, engine TEXT NOT NULL,
                engine_version TEXT NOT NULL, database TEXT NOT NULL, ran_at TEXT NOT NULL, ran_by TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS data_check_runs_check ON data_check_runs(project_id, check_id, ran_at)")
            # Who took which package. The values that a developer typed into the rule are in the package only.
            db.execute("""CREATE TABLE IF NOT EXISTS data_repairs (
                repair_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, check_id TEXT NOT NULL,
                check_version INTEGER NOT NULL, digest TEXT NOT NULL, rule TEXT NOT NULL, column_name TEXT NOT NULL,
                repair_table TEXT NOT NULL, row_limit INTEGER NOT NULL, rows_to_change INTEGER NOT NULL,
                cause TEXT NOT NULL, cause_revision TEXT, environment TEXT NOT NULL, engine TEXT NOT NULL,
                database TEXT NOT NULL, previewed_at TEXT NOT NULL, downloaded_by TEXT NOT NULL, downloaded_at TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS data_repairs_check ON data_repairs(project_id, check_id, downloaded_at)")
            db.execute("""CREATE TABLE IF NOT EXISTS data_check_environments (
                project_id TEXT NOT NULL, environment TEXT NOT NULL, enabled INTEGER NOT NULL,
                changed_by TEXT NOT NULL, changed_at TEXT NOT NULL, PRIMARY KEY (project_id, environment))""")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """One transaction. It takes the write lock first, so a state that was checked is the state that is changed."""
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    # checks

    def create(self, project_id: str, check: Check, *, origin: str, actor: str, revision_id: str = "",
               source_references: list[dict[str, Any]] | None = None,
               rule_document_id: str | None = None) -> dict[str, Any]:
        if origin not in ORIGINS:
            raise ValueError(f"Unknown origin: {origin}.")
        check = parse_check(check.definition)
        now, check_id = _now(), f"dc_{uuid4().hex}"
        namespace, table = check.table
        with self._connect() as db:
            db.execute("INSERT INTO data_checks VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (check_id, project_id, revision_id, 1, check.digest(), namespace or "", table,
                        json.dumps(check.definition), origin, json.dumps(source_references or []), rule_document_id,
                        "draft", actor, now, actor, now))
            return self._get(db, project_id, check_id)

    def get(self, project_id: str, check_id: str) -> dict[str, Any]:
        """The check, or KeyError when this project has none with that id."""
        with self._connect() as db:
            return self._get(db, project_id, check_id)

    def list(self, project_id: str, *, namespace: str | None = None, table: str | None = None) -> list[dict[str, Any]]:
        """Checks of the project, newest first, each with its latest run. A check that names no namespace belongs to every one."""
        where, values = "project_id=?", [project_id]
        if namespace is not None:
            where += " AND namespace IN (?, '')"
            values.append(namespace)
        if table is not None:
            where += " AND table_name=?"
            values.append(table)
        with self._connect() as db:
            checks = [self._check(row) for row in db.execute(
                f"SELECT * FROM data_checks WHERE {where} ORDER BY created_at DESC, rowid DESC", values)]
            for check in checks:
                runs = self._runs(db, check, 1)
                check["latest_run"] = runs[0] if runs else None
        return checks

    def change(self, project_id: str, check_id: str, check: Check, *, version: int, actor: str) -> dict[str, Any]:
        """A new definition makes a new version, which a person has to confirm again."""
        check = parse_check(check.definition)
        namespace, table = check.table
        with self._connect() as db:
            current = self._expect(db, project_id, check_id, version)
            if check.digest() == current["digest"]:
                return current
            db.execute("""UPDATE data_checks SET version=version+1, digest=?, namespace=?, table_name=?,
                          definition_json=?, status='draft', updated_by=?, updated_at=? WHERE check_id=?""",
                       (check.digest(), namespace or "", table, json.dumps(check.definition), actor, _now(), check_id))
            return self._get(db, project_id, check_id)

    def set_status(self, project_id: str, check_id: str, status: str, *, version: int, actor: str) -> dict[str, Any]:
        """``version`` is the one the person saw, so nobody confirms a definition that changed under them."""
        if status not in STATUSES:
            raise ValueError(f"Unknown status: {status}.")
        with self._connect() as db:
            self._expect(db, project_id, check_id, version)
            db.execute("UPDATE data_checks SET status=?, updated_by=?, updated_at=? WHERE check_id=?",
                       (status, actor, _now(), check_id))
            return self._get(db, project_id, check_id)

    def delete(self, project_id: str, check_id: str) -> None:
        with self._connect() as db:
            self._get(db, project_id, check_id)
            db.execute("DELETE FROM data_check_runs WHERE project_id=? AND check_id=?", (project_id, check_id))
            db.execute("DELETE FROM data_repairs WHERE project_id=? AND check_id=?", (project_id, check_id))
            db.execute("DELETE FROM data_checks WHERE project_id=? AND check_id=?", (project_id, check_id))

    # runs

    def record_run(self, project_id: str, check_id: str, *, digest: str, receipt: str, summary: dict[str, Any],
                   source: dict[str, Any], actor: str) -> dict[str, Any]:
        """Store a verified summary. Sending the same signed result again returns the run it already made."""
        with self._connect() as db:
            check = self._get(db, project_id, check_id)
            known = db.execute("SELECT * FROM data_check_runs WHERE receipt=? AND project_id=? AND check_id=?",
                               (receipt, project_id, check_id)).fetchone()
            if known is not None:
                return self._run(known, check)
            if check["digest"] != digest:
                raise Conflict("The check changed after this run was started. Run it again.")
            if check["status"] != "confirmed":
                raise Conflict("Confirm the check before you run it.")
            values = {"run_id": f"dcr_{uuid4().hex}", "project_id": project_id, "check_id": check_id,
                      "check_version": check["version"], "receipt": receipt, "ran_by": actor,
                      **{name: summary.get(name) for name in _COUNTS + _TIMES},
                      **{name: source[name] for name in _SOURCE}}
            db.execute(f"INSERT INTO data_check_runs ({','.join(values)}) VALUES ({','.join('?' * len(values))})",
                       tuple(values.values()))
            return self._runs(db, check, 1, run_id=values["run_id"])[0]

    def runs(self, project_id: str, check_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as db:
            return self._runs(db, self._get(db, project_id, check_id), limit)

    # repairs

    def record_repair(self, project_id: str, check_id: str, *, version: int, actor: str, **facts: Any) -> dict[str, Any]:
        """One download. The check has to be the confirmed version that the package was made for."""
        with self._connect() as db:
            check = self._expect(db, project_id, check_id, version)
            if check["status"] != "confirmed":
                raise Conflict("Confirm the check before you repair its rows.")
            values = {"repair_id": f"dr_{uuid4().hex}", "project_id": project_id, "check_id": check_id, "check_version": version,
                      "downloaded_by": actor, "downloaded_at": _now(), **facts}
            db.execute(f"INSERT INTO data_repairs ({','.join(values)}) VALUES ({','.join('?' * len(values))})", tuple(values.values()))
        return values

    def repairs(self, project_id: str, check_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as db:
            self._get(db, project_id, check_id)
            return [dict(row) for row in db.execute("""SELECT * FROM data_repairs WHERE project_id=? AND check_id=?
                                                       ORDER BY downloaded_at DESC, rowid DESC LIMIT ?""", (project_id, check_id, limit))]

    # environments

    def set_environment(self, project_id: str, environment: str, enabled: bool, *, actor: str) -> dict[str, Any]:
        with self._connect() as db:
            db.execute("INSERT OR REPLACE INTO data_check_environments VALUES (?,?,?,?,?)",
                       (project_id, environment, int(enabled), actor, _now()))
        return next(row for row in self.environments(project_id) if row["environment"] == environment)

    def environments(self, project_id: str) -> list[dict[str, Any]]:
        """Environments an admin has decided about. One that is not listed is not enabled."""
        with self._connect() as db:
            rows = db.execute("""SELECT environment, enabled, changed_by, changed_at FROM data_check_environments
                                 WHERE project_id=? ORDER BY environment""", (project_id,)).fetchall()
        return [{**dict(row), "enabled": bool(row["enabled"])} for row in rows]

    # rows

    def _get(self, db: sqlite3.Connection, project_id: str, check_id: str) -> dict[str, Any]:
        row = db.execute("SELECT * FROM data_checks WHERE project_id=? AND check_id=?", (project_id, check_id)).fetchone()
        if row is None:
            raise KeyError(check_id)
        return self._check(row)

    def _expect(self, db: sqlite3.Connection, project_id: str, check_id: str, version: int) -> dict[str, Any]:
        check = self._get(db, project_id, check_id)
        if check["version"] != version:
            raise Conflict("Someone changed this check. Reload it and try again.")
        return check

    def _runs(self, db: sqlite3.Connection, check: dict[str, Any], limit: int,
              run_id: str | None = None) -> list[dict[str, Any]]:
        extra, values = ("", ()) if run_id is None else (" AND run_id=?", (run_id,))
        rows = db.execute(f"""SELECT * FROM data_check_runs WHERE project_id=? AND check_id=?{extra}
                              ORDER BY ran_at DESC, rowid DESC LIMIT ?""",
                          (check["project_id"], check["check_id"], *values, limit))
        return [self._run(row, check) for row in rows]

    @staticmethod
    def _check(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["source_references"] = json.loads(item.pop("source_references_json"))
        item["definition"] = json.loads(item.pop("definition_json"))
        item["table"] = item.pop("table_name")
        item["kind"] = item["definition"]["kind"]
        return item

    @staticmethod
    def _run(row: sqlite3.Row, check: dict[str, Any]) -> dict[str, Any]:
        item = dict(row)
        del item["receipt"]
        item["older_version"] = item["check_version"] != check["version"]
        return item
