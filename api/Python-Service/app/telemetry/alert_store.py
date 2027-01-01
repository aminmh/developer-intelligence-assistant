"""Runtime performance alerts on disk: what was found, who showed it, and which problems stay quiet
(.archcore/runtime-telemetry/runtime-performance-alerts.spec.md)."""
from __future__ import annotations

from pathlib import Path
import sqlite3
import time
from typing import Any
from uuid import uuid4

KEEP_SECONDS = 7 * 24 * 3600
# The claimer that stands for the desktop helper; a browser claims with its user's id.
DESKTOP = "desktop"
_FIELDS = ("project_id", "revision_id", "trace_id", "kind", "title", "body", "panel")


def store_path() -> Path:
    from data_admin.paths import sqlite_files

    path = sqlite_files()["runtime_alerts"]
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


class AlertStore:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else store_path()
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS alerts (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, project_id TEXT NOT NULL,
                revision_id TEXT NOT NULL, trace_id TEXT, kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
                panel TEXT, created_at REAL NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS alert_claims (
                alert_id TEXT NOT NULL, claimer TEXT NOT NULL, claimed_at REAL NOT NULL, PRIMARY KEY (alert_id, claimer))""")
            db.execute("CREATE TABLE IF NOT EXISTS alert_quiet ("
                       "project_id TEXT NOT NULL, problem TEXT NOT NULL, alerted_at REAL NOT NULL, PRIMARY KEY (project_id, problem))")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def take_unless_quiet(self, project_id: str, problems: list[str], quiet_seconds: float, now: float | None = None) -> set[str]:
        """The problems of a project that may alert now. They stay quiet from this moment on."""
        now = time.time() if now is None else now
        allowed: set[str] = set()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for problem in dict.fromkeys(problems):
                row = db.execute("SELECT alerted_at FROM alert_quiet WHERE project_id=? AND problem=?",
                                 (project_id, problem)).fetchone()
                if row is not None and now - row["alerted_at"] < quiet_seconds:
                    continue
                db.execute("INSERT OR REPLACE INTO alert_quiet VALUES (?, ?, ?)", (project_id, problem, now))
                allowed.add(problem)
        return allowed

    def add(self, alerts: list[dict[str, Any]], now: float | None = None) -> None:
        now = time.time() if now is None else now
        with self._connect() as db:
            for alert in alerts:
                db.execute(f"INSERT INTO alerts (id, {', '.join(_FIELDS)}, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           ("alert_" + uuid4().hex, *(alert.get(name) for name in _FIELDS), now))
            db.execute("DELETE FROM alert_claims WHERE alert_id IN (SELECT id FROM alerts WHERE created_at < ?)",
                       (now - KEEP_SECONDS,))
            db.execute("DELETE FROM alerts WHERE created_at < ?", (now - KEEP_SECONDS,))
            db.execute("DELETE FROM alert_quiet WHERE alerted_at < ?", (now - KEEP_SECONDS,))

    def latest_seq(self) -> int:
        with self._connect() as db:
            return int(db.execute("SELECT COALESCE(MAX(seq), 0) FROM alerts").fetchone()[0])

    def after(self, seq: int, limit: int = 50) -> list[dict[str, Any]]:
        """Alerts newer than ``seq``, oldest first."""
        with self._connect() as db:
            return [dict(row) for row in
                    db.execute("SELECT * FROM alerts WHERE seq > ? ORDER BY seq LIMIT ?", (seq, limit))]

    def get(self, alert_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone()
        return dict(row) if row else None

    def unclaimed(self, min_age: float, max_age: float, now: float | None = None) -> list[dict[str, Any]]:
        """Alerts nobody has shown yet, inside this age range."""
        now = time.time() if now is None else now
        with self._connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM alerts WHERE created_at <= ? AND created_at >= ? "
                "AND NOT EXISTS (SELECT 1 FROM alert_claims WHERE alert_id = alerts.id) ORDER BY seq LIMIT 20",
                (now - min_age, now - max_age))]

    def claim(self, alert_id: str, claimer: str) -> bool:
        """Whether ``claimer`` is the one to show this alert.

        Each user shows it once, in one tab. The desktop helper shows it only when no browser did, and after it
        no browser shows it again.
        """
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM alerts WHERE id=?", (alert_id,)).fetchone() is None:
                return False
            claimed = {row["claimer"] for row in
                       db.execute("SELECT claimer FROM alert_claims WHERE alert_id=?", (alert_id,))}
            if claimer in claimed or DESKTOP in claimed or (claimer == DESKTOP and claimed):
                return False
            db.execute("INSERT INTO alert_claims VALUES (?, ?, ?)", (alert_id, claimer, time.time()))
            return True
