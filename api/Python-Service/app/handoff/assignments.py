"""Assignments and member identities (@.archcore/project-handoff/project-handoff-and-re-entry.spec.md, clauses 1-9).

An assignment is one member's time on one project, opened, changed and closed by the web server's membership
changes. Assignments are descriptive: access is decided by memberships only.
"""
from __future__ import annotations

import re
import sqlite3
from typing import Any, Callable, Iterable
from uuid import uuid4

from handoff.store import HandoffStore, now_iso

ROLES = ("viewer", "operator", "admin")
OPENED_BY = ("membership", "reconcile", "backfill")
MAX_IDENTITIES = 20
_EMAIL = re.compile(r"^[^@\s<>]{1,64}@[^@\s<>]{1,190}\.[^@\s<>]{1,60}$")

# (project_id) -> (revision_id, commit_sha) of the newest ready commit revision, or (None, None).
RevisionLookup = Callable[[str], tuple[str | None, str | None]]
# Called with the store and the closed assignment row after it is committed (holds, pending drafts).
CloseListener = Callable[[HandoffStore, dict[str, Any]], None]

_close_listeners: list[CloseListener] = []


class AssignmentError(ValueError):
    pass


def on_close(listener: CloseListener) -> None:
    """Register work that follows a closed assignment. Listeners run after the close is stored."""
    if listener not in _close_listeners:
        _close_listeners.append(listener)


def newest_commit_revision(project_id: str) -> tuple[str | None, str | None]:
    """The newest ready revision of an uploaded or Git-synchronized commit; working trees do not count."""
    try:
        from telemetry.registry import default_registry

        revision = default_registry().latest_ready(project_id, ("upload", "git"))
    except Exception:  # noqa: BLE001 — a missing registry leaves the revision empty, never blocks a membership
        return None, None
    if not revision:
        return None, None
    sha = revision.get("commit_sha") or revision.get("source_ref")
    return revision.get("revision_id"), sha if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{7,64}", sha) else None


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row else None


def _check(project_id: str, subject: str, role: str | None) -> None:
    from telemetry.snapshot import validate_project_id

    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise AssignmentError("Invalid project identity.") from exc
    if not isinstance(subject, str) or not subject or len(subject) > 256:
        raise AssignmentError("Invalid subject.")
    if role is not None and role not in ROLES:
        raise AssignmentError("Invalid role.")


def open_assignment(db: sqlite3.Connection, project_id: str, subject: str) -> dict[str, Any] | None:
    return _row(db.execute("SELECT * FROM handoff_assignments WHERE project_id=? AND subject=? AND ended_at IS NULL",
                           (project_id, subject)).fetchone())


def _open(db: sqlite3.Connection, project_id: str, subject: str, role: str, opened_by: str,
          revisions: RevisionLookup, at: str) -> dict[str, Any]:
    revision_id, _sha = revisions(project_id)
    assignment_id = "asg_" + uuid4().hex
    db.execute("""INSERT INTO handoff_assignments(assignment_id, project_id, subject, role, started_at,
                  start_revision_id, opened_by) VALUES(?, ?, ?, ?, ?, ?, ?)""",
               (assignment_id, project_id, subject, role, at, revision_id, opened_by))
    return _row(db.execute("SELECT * FROM handoff_assignments WHERE assignment_id=?", (assignment_id,)).fetchone())


def _close(db: sqlite3.Connection, assignment: dict[str, Any], closed_by: str, revisions: RevisionLookup,
           at: str) -> dict[str, Any]:
    revision_id, sha = revisions(assignment["project_id"])
    db.execute("""UPDATE handoff_assignments SET ended_at=?, end_revision_id=?, end_commit_sha=?, closed_by=?
                  WHERE assignment_id=? AND ended_at IS NULL""",
               (at, revision_id, sha, closed_by, assignment["assignment_id"]))
    return _row(db.execute("SELECT * FROM handoff_assignments WHERE assignment_id=?",
                           (assignment["assignment_id"],)).fetchone())


def _notify(store: HandoffStore, closed: Iterable[dict[str, Any]]) -> None:
    for assignment in closed:
        for listener in list(_close_listeners):
            try:
                listener(store, assignment)
            except Exception:  # noqa: BLE001 — follow-up work never undoes a membership change
                import logging

                logging.getLogger(__name__).exception("Handoff close listener failed for %s", assignment["assignment_id"])


def apply_membership(store: HandoffStore, project_id: str, subject: str, role: str | None, *,
                     revisions: RevisionLookup = newest_commit_revision) -> dict[str, Any]:
    """One membership change: ``role`` set grants or changes it, ``None`` removes it (clauses 1-3).

    Idempotent per (project, subject): granting twice keeps one open assignment, removing twice closes one.
    """
    _check(project_id, subject, role)
    at = now_iso()
    closed: list[dict[str, Any]] = []
    with store.connect() as db:
        current = open_assignment(db, project_id, subject)
        if role is None:
            if current:
                closed.append(_close(db, current, "membership", revisions, at))
            result = {"action": "closed" if closed else "none", "assignment": closed[0] if closed else None}
        elif current is None:
            result = {"action": "opened", "assignment": _open(db, project_id, subject, role, "membership", revisions, at)}
        elif current["role"] != role:
            db.execute("UPDATE handoff_assignments SET role=? WHERE assignment_id=?", (role, current["assignment_id"]))
            result = {"action": "updated", "assignment": {**current, "role": role}}
        else:
            result = {"action": "none", "assignment": current}
    _notify(store, closed)
    return result


def reconcile(store: HandoffStore, memberships: list[dict[str, Any]], *,
              revisions: RevisionLookup = newest_commit_revision) -> dict[str, int]:
    """Make open assignments match the full membership list (clause 4); the first run backfills (clause 5)."""
    wanted: dict[tuple[str, str], str] = {}
    for row in memberships:
        if not isinstance(row, dict):
            raise AssignmentError("Each membership must be an object.")
        project_id, subject, role = row.get("project_id"), row.get("subject"), row.get("role")
        _check(project_id, subject, role)
        if role is None:
            raise AssignmentError("Invalid role.")
        wanted[(project_id, subject)] = role
    backfill = store.meta("backfilled_at") is None
    opened_by = "backfill" if backfill else "reconcile"
    at = now_iso()
    counts = {"opened": 0, "closed": 0, "updated": 0}
    closed: list[dict[str, Any]] = []
    with store.connect() as db:
        current = {(row["project_id"], row["subject"]): dict(row)
                   for row in db.execute("SELECT * FROM handoff_assignments WHERE ended_at IS NULL")}
        for key, role in wanted.items():
            existing = current.get(key)
            if existing is None:
                _open(db, key[0], key[1], role, opened_by, revisions, at)
                counts["opened"] += 1
            elif existing["role"] != role:
                db.execute("UPDATE handoff_assignments SET role=? WHERE assignment_id=?", (role, existing["assignment_id"]))
                counts["updated"] += 1
        for key, existing in current.items():
            if key not in wanted:
                closed.append(_close(db, existing, "reconcile", revisions, at))
                counts["closed"] += 1
        if backfill:
            db.execute("INSERT OR REPLACE INTO handoff_meta(key, value) VALUES('backfilled_at', ?)", (at,))
    _notify(store, closed)
    return {**counts, "backfill": backfill}


def list_assignments(store: HandoffStore, project_id: str) -> list[dict[str, Any]]:
    _check(project_id, "-", None)
    with store.connect() as db:
        rows = db.execute("""SELECT * FROM handoff_assignments WHERE project_id=?
                             ORDER BY started_at DESC, rowid DESC""", (project_id,)).fetchall()
    return [dict(row) for row in rows]


def assignments_of(store: HandoffStore, project_id: str, subject: str) -> list[dict[str, Any]]:
    with store.connect() as db:
        rows = db.execute("""SELECT * FROM handoff_assignments WHERE project_id=? AND subject=?
                             ORDER BY started_at DESC, rowid DESC""", (project_id, subject)).fetchall()
    return [dict(row) for row in rows]


def record_last_seen(store: HandoffStore, project_id: str, subject: str, revision_id: str | None) -> None:
    """Clause 6: the head revision of the member's latest brief, on their open assignment."""
    if not revision_id:
        return
    with store.connect() as db:
        db.execute("""UPDATE handoff_assignments SET last_seen_revision_id=?, last_seen_at=?
                      WHERE project_id=? AND subject=? AND ended_at IS NULL""",
                   (revision_id, now_iso(), project_id, subject))


# --- identities (clauses 7-9) -------------------------------------------------------------------------------


def normalize_email(email: Any) -> str:
    if not isinstance(email, str):
        raise AssignmentError("Invalid e-mail address.")
    value = email.strip().lower()
    if len(value) > 254 or not _EMAIL.match(value):
        raise AssignmentError("Invalid e-mail address.")
    return value


def _check_subject(subject: str) -> None:
    if not isinstance(subject, str) or not subject or len(subject) > 256:
        raise AssignmentError("Invalid subject.")


def record_oidc_email(store: HandoffStore, subject: str, email: Any) -> None:
    """Clause 7: the address the identity provider reported at sign-in."""
    _check_subject(subject)
    value = normalize_email(email)
    with store.connect() as db:
        db.execute("""INSERT INTO handoff_identities(subject, email, source, added_at) VALUES(?, ?, 'oidc', ?)
                      ON CONFLICT(subject, email) DO UPDATE SET source='oidc'""", (subject, value, now_iso()))


def identities(store: HandoffStore, subject: str) -> list[dict[str, Any]]:
    _check_subject(subject)
    with store.connect() as db:
        rows = db.execute("SELECT email, source, added_at FROM handoff_identities WHERE subject=? ORDER BY added_at, email",
                          (subject,)).fetchall()
    return [dict(row) for row in rows]


def add_identity(store: HandoffStore, subject: str, email: Any) -> list[dict[str, Any]]:
    """Clause 9: a member adds a commit address to their own identities only."""
    _check_subject(subject)
    value = normalize_email(email)
    with store.connect() as db:
        count = db.execute("SELECT COUNT(*) FROM handoff_identities WHERE subject=?", (subject,)).fetchone()[0]
        exists = db.execute("SELECT 1 FROM handoff_identities WHERE subject=? AND email=?", (subject, value)).fetchone()
        if not exists and count >= MAX_IDENTITIES:
            raise AssignmentError(f"At most {MAX_IDENTITIES} addresses can be kept.")
        db.execute("INSERT OR IGNORE INTO handoff_identities(subject, email, source, added_at) VALUES(?, ?, 'member', ?)",
                   (subject, value, now_iso()))
    return identities(store, subject)


def remove_identity(store: HandoffStore, subject: str, email: Any) -> list[dict[str, Any]]:
    _check_subject(subject)
    value = normalize_email(email)
    with store.connect() as db:
        db.execute("DELETE FROM handoff_identities WHERE subject=? AND email=?", (subject, value))
    return identities(store, subject)


def addresses_of(store: HandoffStore, subject: str) -> set[str]:
    """Clause 8: only the member's own addresses, lowercased for case-insensitive matching."""
    return {row["email"] for row in identities(store, subject)}


def matches_member(addresses: set[str], author_email: str | None) -> bool:
    return bool(author_email) and author_email.strip().lower() in addresses
