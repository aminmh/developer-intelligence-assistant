"""SQLite store for check-ins, their lifecycle and their activity log
(.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T1).

Lifecycle: open → in_progress → awaiting_verification → resolved, with the side exits snoozed (until a
date) and dismissed (with a listed reason). Only verification resolves a check-in; a resolved or
dismissed check-in leaves its state only by reopening, which counts.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

STATUSES = ("open", "in_progress", "awaiting_verification", "resolved", "snoozed", "dismissed")
DISMISS_REASONS = ("noise", "duplicate", "wont_fix", "not_mine", "other")
ANALYSIS_RATINGS = ("helpful", "not_helpful")

# Allowed moves; anything else raises InvalidTransition.
_TRANSITIONS: dict[str, frozenset[str]] = {
    "open": frozenset({"in_progress", "awaiting_verification", "snoozed", "dismissed"}),
    "in_progress": frozenset({"open", "awaiting_verification", "snoozed", "dismissed"}),
    "awaiting_verification": frozenset({"open", "in_progress", "resolved"}),
    "resolved": frozenset({"open"}),
    "snoozed": frozenset({"open", "in_progress", "dismissed"}),
    "dismissed": frozenset({"open"}),
}
# Moving back to open from these states is a reopen and increments reopen_count.
_REOPEN_FROM = frozenset({"awaiting_verification", "resolved", "dismissed"})
# Moves that mean someone is working on a held check-in, which releases it from the digest (spec 5).
_RELEASES_HELD = frozenset({"in_progress", "awaiting_verification"})
DEFAULT_WEEKLY_BUDGET = 10
_UPDATABLE = frozenset({"title", "severity", "owner_sub", "due_at", "evidence"})


def _first_seen_before(check_in: dict[str, Any], cutoff: str) -> bool:
    first_seen = (check_in.get("evidence") or {}).get("first_seen")
    try:
        return bool(first_seen) and parse_time(first_seen) < parse_time(cutoff)
    except (TypeError, ValueError):
        return False


class InvalidTransition(ValueError):
    def __init__(self, current: str, target: str):
        super().__init__(f"A check-in cannot move from {current} to {target}.")
        self.current, self.target = current, target


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_time(value: str) -> datetime:
    """An ISO-8601 time (``Z`` or offset); naive times count as UTC."""
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def week_start(moment: datetime | None = None) -> datetime:
    """Monday 00:00 UTC of the week holding ``moment``."""
    now = (moment or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return datetime(now.year, now.month, now.day, tzinfo=timezone.utc) - timedelta(days=now.weekday())


def store_path() -> Path:
    from telemetry.sentry.connection import store_path as sentry_store_path

    return sentry_store_path().with_name("checkins.sqlite")


class CheckInStore:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else store_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS check_ins (
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL, fingerprint TEXT NOT NULL, kind TEXT NOT NULL,
                source TEXT NOT NULL, title TEXT NOT NULL, severity TEXT NOT NULL, status TEXT NOT NULL,
                owner_sub TEXT, due_at TEXT, reopen_count INTEGER NOT NULL DEFAULT 0, done_at TEXT,
                snooze_until TEXT, dismiss_reason TEXT, dismiss_note TEXT, evidence_json TEXT NOT NULL,
                status_at TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                UNIQUE (project_id, fingerprint))""")
            db.execute("CREATE INDEX IF NOT EXISTS check_ins_owner ON check_ins(owner_sub, status)")
            # The rule that opened a check-in, and its verification window (check-in-rules spec 8 and 13).
            columns = {row[1] for row in db.execute("PRAGMA table_info(check_ins)")}
            # ``held``: past its owner's weekly budget, kept for the digest (digest-and-noise-budget spec 1).
            for column, kind in (("rule_id", "TEXT"), ("rule_version", "INTEGER"), ("quiet_hours", "INTEGER"),
                                 ("held", "INTEGER NOT NULL DEFAULT 0")):
                if column not in columns:
                    db.execute(f"ALTER TABLE check_ins ADD COLUMN {column} {kind}")
            db.execute("""CREATE TABLE IF NOT EXISTS check_in_activity (
                id INTEGER PRIMARY KEY AUTOINCREMENT, check_in_id TEXT NOT NULL, actor TEXT NOT NULL,
                action TEXT NOT NULL, from_status TEXT, to_status TEXT, reason TEXT, note TEXT,
                created_at TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS check_in_activity_item ON check_in_activity(check_in_id, id)")
            db.execute("""CREATE TABLE IF NOT EXISTS check_in_projects (
                project_id TEXT PRIMARY KEY, default_owner_sub TEXT, updated_at TEXT NOT NULL)""")
            # ``backlog_cutoff``: when the project's first Sentry sync ran; issues first seen before it are backlog,
            # planned through the improvement plan instead of opened as check-ins (check-in-rules spec 23-26).
            if "backlog_cutoff" not in {row[1] for row in db.execute("PRAGMA table_info(check_in_projects)")}:
                db.execute("ALTER TABLE check_in_projects ADD COLUMN backlog_cutoff TEXT")
            db.execute("""CREATE TABLE IF NOT EXISTS check_in_owner_map (
                project_id TEXT NOT NULL, handle TEXT NOT NULL, owner_sub TEXT NOT NULL, updated_at TEXT NOT NULL,
                PRIMARY KEY (project_id, handle))""")
            db.execute("""CREATE TABLE IF NOT EXISTS check_in_user_settings (
                owner_sub TEXT PRIMARY KEY, weekly_budget INTEGER NOT NULL, updated_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS check_in_analyses (
                check_in_id TEXT PRIMARY KEY, result_json TEXT NOT NULL, model TEXT NOT NULL, provider TEXT NOT NULL,
                created_at TEXT NOT NULL, rating TEXT, rated_by TEXT, rated_at TEXT)""")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["evidence"] = json.loads(item.pop("evidence_json"))
        item["held"] = bool(item.get("held"))
        return item

    @staticmethod
    def _log(db: sqlite3.Connection, check_in_id: str, actor: str, action: str, *, from_status: str | None = None,
             to_status: str | None = None, reason: str | None = None, note: str | None = None) -> None:
        db.execute("INSERT INTO check_in_activity (check_in_id, actor, action, from_status, to_status, reason, note, "
                   "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                   (check_in_id, actor, action, from_status, to_status, reason, note, now_iso()))

    def create(self, project_id: str, fingerprint: str, *, title: str, kind: str, source: str, severity: str,
               evidence: dict[str, Any], actor: str, owner_sub: str | None = None,
               due_at: str | None = None, rule_id: str | None = None, rule_version: int | None = None,
               quiet_hours: int | None = None) -> dict[str, Any]:
        """Open a new check-in; one per project and fingerprint (raises ValueError on a duplicate)."""
        check_in_id, now = "ci_" + uuid4().hex, now_iso()
        with self._connect() as db:
            held = self._over_budget(db, owner_sub, severity)
            try:
                db.execute("""INSERT INTO check_ins (id, project_id, fingerprint, kind, source, title, severity,
                    status, owner_sub, due_at, evidence_json, status_at, created_at, updated_at, rule_id, rule_version,
                    quiet_hours, held) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (check_in_id, project_id, fingerprint, kind, source, title[:300], severity, owner_sub,
                            due_at, json.dumps(evidence), now, now, now, rule_id, rule_version, quiet_hours, int(held)))
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"A check-in for {fingerprint} already exists in {project_id}.") from exc
            self._log(db, check_in_id, actor, "created", to_status="open")
        return self.get(check_in_id)

    # ---- weekly noise budget (.archcore/check-in-calendar/check-in-digest-and-noise-budget.spec.md 1-5) ----------

    def weekly_budget(self, owner_sub: str) -> int:
        with self._connect() as db:
            row = db.execute("SELECT weekly_budget FROM check_in_user_settings WHERE owner_sub=?", (owner_sub,)).fetchone()
        return int(row["weekly_budget"]) if row else DEFAULT_WEEKLY_BUDGET

    def set_weekly_budget(self, owner_sub: str, budget: int) -> int:
        if isinstance(budget, bool) or not isinstance(budget, int) or not 1 <= budget <= 100:
            raise ValueError("A weekly budget is a whole number from 1 to 100.")
        with self._connect() as db:
            db.execute("INSERT INTO check_in_user_settings (owner_sub, weekly_budget, updated_at) VALUES (?, ?, ?) "
                       "ON CONFLICT(owner_sub) DO UPDATE SET weekly_budget=excluded.weekly_budget, "
                       "updated_at=excluded.updated_at", (owner_sub, budget, now_iso()))
        return budget

    def _over_budget(self, db: sqlite3.Connection, owner_sub: str | None, severity: str) -> bool:
        """Whether a new check-in for ``owner_sub`` goes past their week's budget; critical ones never do."""
        if not owner_sub or severity == "critical":
            return False
        row = db.execute("SELECT weekly_budget FROM check_in_user_settings WHERE owner_sub=?", (owner_sub,)).fetchone()
        budget = int(row["weekly_budget"]) if row else DEFAULT_WEEKLY_BUDGET
        received = db.execute("SELECT COUNT(*) FROM check_ins WHERE owner_sub=? AND held=0 AND created_at>=?",
                              (owner_sub, week_start().isoformat())).fetchone()[0]
        return received >= budget

    def get(self, check_in_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM check_ins WHERE id=?", (check_in_id,)).fetchone()
        if row is None:
            raise KeyError(check_in_id)
        return self._row(row)

    def find(self, project_id: str, fingerprint: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM check_ins WHERE project_id=? AND fingerprint=?",
                             (project_id, fingerprint)).fetchone()
        return self._row(row) if row else None

    def list(self, *, project_id: str | None = None, owner_sub: str | None = None, status: str | None = None,
             held: bool | None = None, limit: int = 200) -> list[dict[str, Any]]:
        sql, params = "SELECT * FROM check_ins WHERE 1=1", []
        for column, value in (("project_id", project_id), ("owner_sub", owner_sub), ("status", status),
                              ("held", None if held is None else int(held))):
            if value is not None:
                sql += f" AND {column}=?"
                params.append(value)
        sql += " ORDER BY COALESCE(due_at, '9999'), created_at, fingerprint LIMIT ?"
        with self._connect() as db:
            rows = db.execute(sql, (*params, max(1, min(limit, 1000)))).fetchall()
        return [self._row(row) for row in rows]

    def update(self, check_in_id: str, *, actor: str = "system", **fields: Any) -> dict[str, Any]:
        """Change descriptive fields (title, severity, owner_sub, due_at, evidence) without a status move."""
        unknown = set(fields) - _UPDATABLE
        if unknown:
            raise ValueError(f"Check-in fields cannot be updated: {', '.join(sorted(unknown))}.")
        if not fields:
            return self.get(check_in_id)
        columns = {("evidence_json" if k == "evidence" else k): (json.dumps(v) if k == "evidence" else v)
                   for k, v in fields.items()}
        assignments = ", ".join(f"{column}=?" for column in columns)
        with self._connect() as db:
            changed = db.execute(f"UPDATE check_ins SET {assignments}, updated_at=? WHERE id=?",
                                 (*columns.values(), now_iso(), check_in_id)).rowcount
            if not changed:
                raise KeyError(check_in_id)
            if "owner_sub" in fields:
                self._log(db, check_in_id, actor, "assigned", note=fields["owner_sub"])
        return self.get(check_in_id)

    def transition(self, check_in_id: str, target: str, *, actor: str, reason: str | None = None,
                   note: str | None = None, snooze_until: str | None = None) -> dict[str, Any]:
        """Move a check-in along its lifecycle and log the move. Raises InvalidTransition or ValueError."""
        if target not in STATUSES:
            raise ValueError(f"Unknown check-in status: {target}.")
        current = self.get(check_in_id)
        if target not in _TRANSITIONS[current["status"]]:
            raise InvalidTransition(current["status"], target)
        if target == "dismissed" and reason not in DISMISS_REASONS:
            raise ValueError(f"Dismissing needs a reason: one of {', '.join(DISMISS_REASONS)}.")
        if target == "snoozed":
            if not snooze_until:
                raise ValueError("Snoozing needs a return date.")
            try:
                returns_at = parse_time(snooze_until)
            except (TypeError, ValueError) as exc:
                raise ValueError("The snooze return date is invalid.") from exc
            if returns_at <= datetime.now(timezone.utc):
                raise ValueError("The snooze return date must be in the future.")
        now = now_iso()
        reopen = target == "open" and current["status"] in _REOPEN_FROM
        with self._connect() as db:
            db.execute("""UPDATE check_ins SET status=?, status_at=?, updated_at=?,
                reopen_count=reopen_count + ?, done_at=?, snooze_until=?, dismiss_reason=?, dismiss_note=?,
                held=CASE WHEN ? THEN 0 ELSE held END WHERE id=?""",
                       (target, now, now, int(reopen),
                        now if target == "awaiting_verification" else (current["done_at"] if target == "resolved" else None),
                        snooze_until if target == "snoozed" else None,
                        reason if target == "dismissed" else None,
                        (note or None) if target == "dismissed" else None,
                        int(target in _RELEASES_HELD), check_in_id))
            self._log(db, check_in_id, actor, "reopened" if reopen else "status", from_status=current["status"],
                      to_status=target, reason=reason, note=note)
        return self.get(check_in_id)

    def default_owner(self, project_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT default_owner_sub FROM check_in_projects WHERE project_id=?",
                             (project_id,)).fetchone()
        return row["default_owner_sub"] if row else None

    def set_default_owner(self, project_id: str, owner_sub: str | None) -> None:
        """The owner new check-ins of a project get; None clears it."""
        with self._connect() as db:
            db.execute("INSERT INTO check_in_projects (project_id, default_owner_sub, updated_at) VALUES (?, ?, ?) "
                       "ON CONFLICT(project_id) DO UPDATE SET default_owner_sub=excluded.default_owner_sub, "
                       "updated_at=excluded.updated_at", (project_id, owner_sub or None, now_iso()))

    # ---- Sentry backlog (.archcore/check-in-calendar/check-in-rules.spec.md 23-26) --------------------------------------

    def backlog_cutoff(self, project_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT backlog_cutoff FROM check_in_projects WHERE project_id=?", (project_id,)).fetchone()
        return row["backlog_cutoff"] if row else None

    def start_backlog(self, project_id: str, now: str | None = None) -> str:
        """The project's backlog cutoff, set once: when its first Sentry check-in was created, else ``now``."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT backlog_cutoff FROM check_in_projects WHERE project_id=?", (project_id,)).fetchone()
            if row and row["backlog_cutoff"]:
                return row["backlog_cutoff"]
            first = db.execute("SELECT MIN(created_at) FROM check_ins WHERE project_id=? AND source='sentry'",
                               (project_id,)).fetchone()[0]
            cutoff = first or now or now_iso()
            db.execute("INSERT INTO check_in_projects (project_id, updated_at, backlog_cutoff) VALUES (?, ?, ?) "
                       "ON CONFLICT(project_id) DO UPDATE SET backlog_cutoff=excluded.backlog_cutoff, "
                       "updated_at=excluded.updated_at", (project_id, now_iso(), cutoff))
        return cutoff

    def untouched_backlog(self, project_id: str) -> list[dict[str, Any]]:
        """Open Sentry check-ins of issues first seen before the cutoff that nobody worked on: never moved,
        reopened, assigned by hand or analyzed. Empty when the project has no cutoff yet."""
        cutoff = self.backlog_cutoff(project_id)
        if not cutoff:
            return []
        with self._connect() as db:
            rows = db.execute("""SELECT c.* FROM check_ins c WHERE c.project_id=? AND c.source='sentry'
                AND c.status='open' AND c.reopen_count=0
                AND NOT EXISTS (SELECT 1 FROM check_in_activity a WHERE a.check_in_id=c.id AND a.action != 'created')
                AND NOT EXISTS (SELECT 1 FROM check_in_analyses n WHERE n.check_in_id=c.id)
                ORDER BY c.created_at, c.id""", (project_id,)).fetchall()
        items = [self._row(row) for row in rows]
        return [item for item in items if _first_seen_before(item, cutoff)]

    def remove_untouched_backlog(self, project_id: str, ids: list[str]) -> int:
        """Remove these check-ins if they are still untouched backlog; their issues stay in the Sentry store."""
        allowed = [item["id"] for item in self.untouched_backlog(project_id) if item["id"] in set(ids)]
        if not allowed:
            return 0
        marks = ",".join("?" for _ in allowed)
        with self._connect() as db:
            db.execute(f"DELETE FROM check_in_activity WHERE check_in_id IN ({marks})", allowed)
            removed = db.execute(f"DELETE FROM check_ins WHERE id IN ({marks})", allowed).rowcount
        return removed

    # ---- CODEOWNERS owner map (.archcore/check-in-calendar/check-in-rules.spec.md clause 12) ----------------------------

    def owner_map(self, project_id: str) -> dict[str, str]:
        """CODEOWNERS handle or email (lowercased) -> project member subject."""
        with self._connect() as db:
            rows = db.execute("SELECT handle, owner_sub FROM check_in_owner_map WHERE project_id=? ORDER BY handle",
                              (project_id,)).fetchall()
        return {row["handle"]: row["owner_sub"] for row in rows}

    def set_owner_map(self, project_id: str, entries: dict[str, str]) -> dict[str, str]:
        """Replace the project's owner map."""
        if len(entries) > 500:
            raise ValueError("An owner map holds at most 500 entries.")
        cleaned = {}
        for handle, owner_sub in entries.items():
            if (not isinstance(handle, str) or not isinstance(owner_sub, str) or not 0 < len(handle.strip()) <= 255
                    or not 0 < len(owner_sub) <= 255 or any(c.isspace() for c in handle.strip())):
                raise ValueError("Each owner-map entry maps one CODEOWNERS handle or email to a member id.")
            cleaned[handle.strip().lower()] = owner_sub
        now = now_iso()
        with self._connect() as db:
            db.execute("DELETE FROM check_in_owner_map WHERE project_id=?", (project_id,))
            db.executemany("INSERT INTO check_in_owner_map (project_id, handle, owner_sub, updated_at) VALUES (?, ?, ?, ?)",
                           [(project_id, handle, owner_sub, now) for handle, owner_sub in cleaned.items()])
        return self.owner_map(project_id)

    # ---- AI root cause (.archcore/check-in-calendar/check-in-root-cause.spec.md clauses 7 and 9) -----------------------

    def analysis(self, check_in_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM check_in_analyses WHERE check_in_id=?", (check_in_id,)).fetchone()
        if row is None:
            return None
        item = dict(row)
        return {**json.loads(item.pop("result_json")), **item}

    def save_analysis(self, check_in_id: str, result: dict[str, Any], *, model: str, provider: str) -> dict[str, Any]:
        """Keep one analysis per check-in: a new one replaces the previous one and clears its rating."""
        self.get(check_in_id)  # KeyError for an unknown check-in
        with self._connect() as db:
            db.execute("INSERT INTO check_in_analyses (check_in_id, result_json, model, provider, created_at) "
                       "VALUES (?, ?, ?, ?, ?) ON CONFLICT(check_in_id) DO UPDATE SET result_json=excluded.result_json, "
                       "model=excluded.model, provider=excluded.provider, created_at=excluded.created_at, "
                       "rating=NULL, rated_by=NULL, rated_at=NULL",
                       (check_in_id, json.dumps(result), model[:200], provider[:32], now_iso()))
        return self.analysis(check_in_id)  # type: ignore[return-value]

    def rate_analysis(self, check_in_id: str, rating: str, *, user: str) -> dict[str, Any]:
        if rating not in ANALYSIS_RATINGS:
            raise ValueError(f"A rating is one of {', '.join(ANALYSIS_RATINGS)}.")
        with self._connect() as db:
            changed = db.execute("UPDATE check_in_analyses SET rating=?, rated_by=?, rated_at=? WHERE check_in_id=?",
                                 (rating, user, now_iso(), check_in_id)).rowcount
        if not changed:
            raise KeyError(check_in_id)
        return self.analysis(check_in_id)  # type: ignore[return-value]

    def log(self, check_in_id: str, actor: str, action: str, *, note: str | None = None) -> None:
        """Record an event that is not a status move, such as an analysis."""
        with self._connect() as db:
            self._log(db, check_in_id, actor, action, note=note)

    def activity(self, check_in_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT actor, action, from_status, to_status, reason, note, created_at "
                              "FROM check_in_activity WHERE check_in_id=? ORDER BY id", (check_in_id,)).fetchall()
        return [dict(row) for row in rows]
