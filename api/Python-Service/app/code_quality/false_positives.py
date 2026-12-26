"""Reviewer marks that an assessment finding is a false positive, remembered for later assessments.

A mark names a rule and category (never a file or line, which move as code changes), carries a short reason and
applies to one project or to every project. Later assessments leave matching findings out of the score and tell the
model the reasons, so it does not raise the same issue again. Reasons are reviewer-written text: they reach the model
only as data, and are length-limited.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from code_quality.categories import CATEGORIES

SCOPES = ("project", "global")
MIN_REASON = 3
MAX_REASON = 300
MAX_MARKS_IN_PROMPT = 40
_RULE = re.compile(r"^[\w.:/@+\- ]{1,200}$")


class FalsePositiveError(ValueError):
    """Safe validation error for a false-positive mark."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class FalsePositiveStore:
    def __init__(self, path=None):
        from data_admin.paths import code_quality_store

        self.path = path or code_quality_store()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS assessment_false_positives (
                mark_id TEXT PRIMARY KEY, scope TEXT NOT NULL, project_id TEXT, rule TEXT NOT NULL, category TEXT NOT NULL,
                file TEXT, line INTEGER, message TEXT, reason TEXT NOT NULL, created_by TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, revoked_at TEXT)""")
            db.execute("CREATE INDEX IF NOT EXISTS assessment_fp_lookup ON assessment_false_positives(scope, project_id, rule, category)")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _public(row: sqlite3.Row) -> dict[str, Any]:
        return {key: row[key] for key in ("mark_id", "scope", "project_id", "rule", "category", "file", "line",
                                          "message", "reason", "created_by", "created_at", "updated_at")}

    def add(self, project_id: str, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        scope = payload.get("scope", "project")
        rule = payload.get("rule")
        category = payload.get("category")
        reason = payload.get("reason")
        if scope not in SCOPES:
            raise FalsePositiveError("Scope must be project or global.")
        if not isinstance(rule, str) or not _RULE.fullmatch(rule.strip()):
            raise FalsePositiveError("The finding's rule is invalid.")
        if category not in CATEGORIES:
            raise FalsePositiveError("The finding's category is invalid.")
        if not isinstance(reason, str) or not MIN_REASON <= len(reason.strip()) <= MAX_REASON:
            raise FalsePositiveError(f"Give a short reason of {MIN_REASON} to {MAX_REASON} characters.")
        file = payload.get("file") if isinstance(payload.get("file"), str) else None
        line = payload.get("line") if type(payload.get("line")) is int and payload["line"] > 0 else None
        message = payload.get("message") if isinstance(payload.get("message"), str) else None
        owner = project_id if scope == "project" else None
        now = _now()
        rule, reason = rule.strip(), " ".join(reason.split())
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT mark_id FROM assessment_false_positives WHERE scope=? AND COALESCE(project_id,'')=? AND rule=? "
                "AND category=? AND revoked_at IS NULL", (scope, owner or "", rule, category)).fetchone()
            if existing:   # one live mark per rule and category: marking again replaces the reason
                db.execute("UPDATE assessment_false_positives SET reason=?, file=?, line=?, message=?, updated_at=?, created_by=? "
                           "WHERE mark_id=?", (reason, (file or "")[:300] or None, line, (message or "")[:240] or None, now, user_id,
                                               existing["mark_id"]))
                mark_id = existing["mark_id"]
            else:
                mark_id = "fp_" + uuid4().hex
                db.execute("INSERT INTO assessment_false_positives(mark_id,scope,project_id,rule,category,file,line,message,reason,"
                           "created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (mark_id, scope, owner, rule, category, (file or "")[:300] or None, line,
                            (message or "")[:240] or None, reason, user_id, now, now))
            row = db.execute("SELECT * FROM assessment_false_positives WHERE mark_id=?", (mark_id,)).fetchone()
        return self._public(row)

    def active_for(self, project_id: str) -> list[dict[str, Any]]:
        """This project's marks plus the global ones, newest first."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM assessment_false_positives WHERE revoked_at IS NULL AND (scope='global' OR project_id=?) "
                "ORDER BY updated_at DESC, rowid DESC", (project_id,)).fetchall()
        return [self._public(row) for row in rows]

    def revoke(self, project_id: str, mark_id: str) -> bool:
        with self._connect() as db:
            return db.execute(
                "UPDATE assessment_false_positives SET revoked_at=? WHERE mark_id=? AND revoked_at IS NULL "
                "AND (scope='global' OR project_id=?)", (_now(), mark_id, project_id)).rowcount > 0


def split_false_positives(rows: list[dict[str, Any]], marks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Rows without a matching mark, and the matching ones flagged with the mark that caught them."""
    if not marks:
        return rows, []
    by_key = {}
    for mark in marks:   # project marks win over global ones for the same key: they are listed newest first, so keep the first
        by_key.setdefault((mark["rule"], mark["category"]), mark)
    kept, suppressed = [], []
    for row in rows:
        mark = by_key.get((row.get("rule"), row.get("category"))) if row.get("kind", "finding") == "finding" else None
        if mark is None:
            kept.append(row)
        else:
            suppressed.append({**row, "false_positive": {"mark_id": mark["mark_id"], "scope": mark["scope"], "reason": mark["reason"]}})
    return kept, suppressed


def prompt_notes(marks: list[dict[str, Any]]) -> list[dict[str, str]]:
    """What the model is told: reviewer-confirmed false positives, as data."""
    return [{"rule": mark["rule"], "category": mark["category"], "reason": mark["reason"][:MAX_REASON],
             "applies_to": "all projects" if mark["scope"] == "global" else "this project"}
            for mark in marks[:MAX_MARKS_IN_PROMPT]]
