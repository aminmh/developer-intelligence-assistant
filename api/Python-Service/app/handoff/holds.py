"""Baseline holds: keep the revision a member left at, as an exception to retention
(@.archcore/project-handoff/project-handoff-and-re-entry.spec.md, clauses 29-34, F7;
@.archcore/project-handoff/handoff-baselines-are-held-by-retention-not-pinned.adr.md).

A hold names a revision, why it is held (``assignment_end`` or ``note_baseline``) and who it is for. It ends
when its beneficiary opens a brief, after 90 days, or when its note is withdrawn. A project holds at most
``MAX_HELD_REVISIONS`` distinct revisions: past that, the holds of the oldest held revision move to the next
newer held revision instead of being released, so nobody who is still away loses their hold (clause 33).
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from handoff.store import HandoffStore, now_iso, parse_time

HOLD_DAYS = 90
MAX_HELD_REVISIONS = 10
REASONS = ("assignment_end", "note_baseline")
logger = logging.getLogger(__name__)

# (project_id, revision_id) -> the revision's row (needs ``state`` and ``created_at``), or None when it is gone.
RevisionLookup = Callable[[str, str], dict[str, Any] | None]


def registry_revision(project_id: str, revision_id: str) -> dict[str, Any] | None:
    from telemetry.registry import default_registry

    return default_registry().get_by_revision_id(project_id, revision_id)


def _expire(db: sqlite3.Connection, project_id: str, at: str) -> None:
    db.execute("""UPDATE handoff_holds SET released_at=?, release_reason='expired'
                  WHERE project_id=? AND released_at IS NULL AND expires_at<=?""", (at, project_id, at))


def _held(db: sqlite3.Connection, project_id: str) -> list[str]:
    return [row[0] for row in db.execute(
        "SELECT DISTINCT revision_id FROM handoff_holds WHERE project_id=? AND released_at IS NULL", (project_id,))]


def _revision_time(project_id: str, revision_id: str, lookup: RevisionLookup, fallback: str) -> str:
    try:
        row = lookup(project_id, revision_id)
    except Exception:  # noqa: BLE001 — ordering falls back to when the hold was made
        row = None
    return (row or {}).get("created_at") or fallback


def hold(store: HandoffStore, project_id: str, revision_id: str | None, reason: str, ref_id: str,
         beneficiary_sub: str | None, *, lookup: RevisionLookup = registry_revision) -> dict[str, Any] | None:
    """Hold a revision for a beneficiary (clauses 29-30). A revision already removed is skipped (F7)."""
    if reason not in REASONS:
        raise ValueError("Invalid hold reason.")
    if not revision_id:
        return None
    try:
        revision = lookup(project_id, revision_id)
    except Exception:  # noqa: BLE001 — an unreadable registry is treated like a removed revision
        revision = None
    if not revision or revision.get("state") != "ready":
        logger.info("handoff_hold_skipped project=%s revision=%s reason=removed", project_id, revision_id)
        return None
    at = now_iso()
    hold_id = "hold_" + uuid4().hex
    expires = (parse_time(at) + timedelta(days=HOLD_DAYS)).isoformat()
    with store.connect() as db:
        _expire(db, project_id, at)
        db.execute("""INSERT INTO handoff_holds(hold_id, project_id, revision_id, reason, ref_id, beneficiary_sub,
                      created_at, expires_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
                   (hold_id, project_id, revision_id, reason, ref_id, beneficiary_sub, at, expires))
        _within_cap(db, project_id, lookup, at)
        row = db.execute("SELECT * FROM handoff_holds WHERE hold_id=?", (hold_id,)).fetchone()
    return dict(row)


def _within_cap(db: sqlite3.Connection, project_id: str, lookup: RevisionLookup, at: str) -> None:
    """Clause 33: merge the oldest held revision into the next newer one until at most the cap remain."""
    held = _held(db, project_id)
    if len(held) <= MAX_HELD_REVISIONS:
        return
    made = {row[0]: row[1] for row in db.execute(
        """SELECT revision_id, MIN(created_at) FROM handoff_holds WHERE project_id=? AND released_at IS NULL
           GROUP BY revision_id""", (project_id,))}
    ordered = sorted(held, key=lambda rev: (_revision_time(project_id, rev, lookup, made[rev]), rev))
    while len(ordered) > MAX_HELD_REVISIONS:
        oldest, newer = ordered[0], ordered[1]
        db.execute("""UPDATE handoff_holds SET moved_from_revision_id=COALESCE(moved_from_revision_id, revision_id),
                      revision_id=?, moved_at=? WHERE project_id=? AND revision_id=? AND released_at IS NULL""",
                   (newer, at, project_id, oldest))
        logger.info("handoff_holds_moved project=%s from=%s to=%s", project_id, oldest, newer)
        ordered.pop(0)


def release_for_beneficiary(store: HandoffStore, project_id: str, subject: str) -> int:
    """Clause 32: the member opened a brief, so the holds kept for them are no longer needed."""
    with store.connect() as db:
        return db.execute("""UPDATE handoff_holds SET released_at=?, release_reason='opened'
                             WHERE project_id=? AND beneficiary_sub=? AND released_at IS NULL""",
                          (now_iso(), project_id, subject)).rowcount


def release_for_note(store: HandoffStore, project_id: str, note_id: str) -> int:
    """Clause 20: a withdrawn note releases its baseline hold."""
    with store.connect() as db:
        return db.execute("""UPDATE handoff_holds SET released_at=?, release_reason='withdrawn'
                             WHERE project_id=? AND reason='note_baseline' AND ref_id=? AND released_at IS NULL""",
                          (now_iso(), project_id, note_id)).rowcount


def active_holds(store: HandoffStore, project_id: str) -> list[dict[str, Any]]:
    at = now_iso()
    with store.connect() as db:
        _expire(db, project_id, at)
        rows = db.execute("""SELECT * FROM handoff_holds WHERE project_id=? AND released_at IS NULL
                             ORDER BY created_at, hold_id""", (project_id,)).fetchall()
    return [dict(row) for row in rows]


def hold_for(store: HandoffStore, project_id: str, beneficiary_sub: str, original_revision_id: str) -> dict[str, Any] | None:
    """The active hold kept for this member whose original revision is ``original_revision_id`` (brief clause 38)."""
    for row in active_holds(store, project_id):
        if row["beneficiary_sub"] == beneficiary_sub and (row["moved_from_revision_id"] or row["revision_id"]) == original_revision_id:
            return row
    return None


def held_revisions(project_id: str, path: Path | str | None = None) -> set[str]:
    """Clause 34, for retention: active held revisions. A missing or unreadable store holds nothing, logged."""
    from handoff.store import store_path

    file = Path(path) if path else store_path()
    if not file.exists():
        return set()
    try:
        db = sqlite3.connect(f"file:{file}?mode=ro", uri=True, timeout=5)
        try:
            at = now_iso()
            rows = db.execute("""SELECT DISTINCT revision_id FROM handoff_holds
                                 WHERE project_id=? AND released_at IS NULL AND expires_at>?""",
                              (project_id, at)).fetchall()
        finally:
            db.close()
    except sqlite3.Error as exc:
        logger.warning("handoff_holds_unreadable project=%s error_type=%s", project_id, type(exc).__name__)
        return set()
    return {row[0] for row in rows}
