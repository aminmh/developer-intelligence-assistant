"""Transfers of open items to a successor, undo, and the unassigned list
(@.archcore/project-handoff/project-handoff-and-re-entry.spec.md, clauses 22-28, F2).
"""
from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

from handoff.assignments import open_assignment
from handoff.items import KINDS, Stores, open_items, owner_of, set_owner
from handoff.store import HandoffStore, now_iso

MAX_ITEMS = 500
logger = logging.getLogger(__name__)


class TransferError(ValueError):
    pass


class TransferForbidden(PermissionError):
    pass


def candidates(stores: Stores, project_id: str, source_sub: str) -> list[dict[str, Any]]:
    """Clause 22: the source member's open check-ins, roadmap cards outside Done and open plan tasks."""
    return open_items(stores, project_id, source_sub)


def _check_target(store: HandoffStore, project_id: str, target_sub: str) -> None:
    with store.connect() as db:
        assignment = open_assignment(db, project_id, target_sub)
    if not assignment or assignment["role"] not in ("operator", "admin"):
        raise TransferForbidden("The target must be a current operator or admin of the project.")


def apply(store: HandoffStore, stores: Stores, project_id: str, actor: str, *, admin: bool, source_sub: Any,
          target_sub: Any, items: Any, note_id: Any = None) -> dict[str, Any]:
    """Clauses 23-26: move each item through its own store and record one row per item with its outcome."""
    if not isinstance(source_sub, str) or not source_sub or not isinstance(target_sub, str) or not target_sub:
        raise TransferError("Give the source and target members.")
    if source_sub == target_sub:
        raise TransferError("The source and target are the same member.")
    if actor != source_sub and not admin:
        raise TransferForbidden("Only the source member or a project admin transfers their items.")
    if not isinstance(items, list) or not items or len(items) > MAX_ITEMS:
        raise TransferError(f"Give between 1 and {MAX_ITEMS} items.")
    if note_id is not None and (not isinstance(note_id, str) or len(note_id) > 100):
        raise TransferError("Invalid note.")
    wanted = []
    for item in items:
        if not isinstance(item, dict) or item.get("kind") not in KINDS or not isinstance(item.get("id"), str):
            raise TransferError(f"Each item needs a kind from {', '.join(KINDS)} and an id.")
        wanted.append((item["kind"], item["id"]))
    _check_target(store, project_id, target_sub)
    stores = stores.ready()   # nothing can move while the check-ins module is off
    batch_id, at, rows = "trb_" + uuid4().hex, now_iso(), []
    for kind, item_id in dict.fromkeys(wanted):
        outcome, detail = "moved", None
        try:
            if owner_of(stores, project_id, kind, item_id) != source_sub:
                outcome, detail = "skipped", "not_owned_by_source"
            else:
                set_owner(stores, project_id, kind, item_id, target_sub, actor=actor)
        except KeyError:
            outcome, detail = "failed", "not_found"
        except Exception as exc:  # noqa: BLE001 — F2: keep what moved, report the rest
            logger.warning("handoff_transfer_failed project=%s kind=%s error_type=%s", project_id, kind, type(exc).__name__)
            outcome, detail = "failed", "store_error"
        rows.append({"transfer_id": "tr_" + uuid4().hex, "kind": kind, "item_id": item_id, "outcome": outcome,
                     "detail": detail})
    with store.connect() as db:
        db.executemany("""INSERT INTO handoff_transfers(transfer_id, batch_id, project_id, note_id, item_kind, item_id,
                          from_sub, to_sub, actor, at, outcome, detail) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       [(row["transfer_id"], batch_id, project_id, note_id, row["kind"], row["item_id"], source_sub,
                         target_sub, actor, at, row["outcome"], row["detail"]) for row in rows])
    return batch(store, project_id, batch_id)


def batch(store: HandoffStore, project_id: str, batch_id: str) -> dict[str, Any]:
    with store.connect() as db:
        rows = [dict(row) for row in db.execute(
            "SELECT * FROM handoff_transfers WHERE project_id=? AND batch_id=? ORDER BY rowid", (project_id, batch_id))]
    if not rows:
        raise KeyError(batch_id)
    counts = {outcome: sum(1 for row in rows if row["outcome"] == outcome) for outcome in ("moved", "failed", "skipped")}
    return {"batch_id": batch_id, "from_sub": rows[0]["from_sub"], "to_sub": rows[0]["to_sub"], "actor": rows[0]["actor"],
            "at": rows[0]["at"], "note_id": rows[0]["note_id"], "counts": counts, "items": rows}


def undo(store: HandoffStore, stores: Stores, project_id: str, batch_id: str, actor: str, *, admin: bool) -> dict[str, Any]:
    """Clause 27: restore only items whose owner is still the transfer's target; report the rest as skipped."""
    current = batch(store, project_id, batch_id)
    if actor not in (current["from_sub"], current["actor"]) and not admin:
        raise TransferForbidden("Only the source member, the requester or a project admin undoes a transfer.")
    stores = stores.ready()
    restored, skipped = [], []
    for row in current["items"]:
        if row["outcome"] != "moved" or row["undone_at"]:
            continue
        try:
            if owner_of(stores, project_id, row["item_kind"], row["item_id"]) != row["to_sub"]:
                skipped.append(row["transfer_id"])
                continue
            set_owner(stores, project_id, row["item_kind"], row["item_id"], row["from_sub"], actor=actor)
            restored.append(row["transfer_id"])
        except Exception as exc:  # noqa: BLE001 — an item that cannot be read is reported, not restored
            logger.warning("handoff_undo_failed project=%s error_type=%s", project_id, type(exc).__name__)
            skipped.append(row["transfer_id"])
    if restored:
        with store.connect() as db:
            db.executemany("UPDATE handoff_transfers SET undone_at=? WHERE transfer_id=?",
                           [(now_iso(), transfer_id) for transfer_id in restored])
    return {**batch(store, project_id, batch_id), "restored": restored, "skipped": skipped}


def unassigned(store: HandoffStore, stores: Stores, project_id: str) -> list[dict[str, Any]]:
    """Clause 28: open items whose owner has no open assignment on the project."""
    with store.connect() as db:
        members = {row[0] for row in db.execute(
            "SELECT subject FROM handoff_assignments WHERE project_id=? AND ended_at IS NULL", (project_id,))}
    return [item for item in open_items(stores, project_id) if item["owner_sub"] not in members]
