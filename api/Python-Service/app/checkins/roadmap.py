"""The project roadmap: plan tasks saved as cards on a board that developers move as they work
(.archcore/check-in-calendar/check-in-roadmap-and-exports.spec.md;
.archcore/check-in-calendar/roadmap-progress-is-set-by-developers-and-verified-by-evidence.adr.md).

One roadmap per project, in ``checkins.sqlite``. Saving a plan adds a card for each task whose lineage the board does
not hold yet; cards already on the board keep their column and ticked steps, so regenerating the plan never resets
progress. People move cards between To do, In progress and Done and tick steps; the evidence never moves a card, it
only says whether a done card is verified, still seen, or whether an open card's problem seems fixed.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from checkins.store import now_iso, parse_time

COLUMNS = ("todo", "in_progress", "done")
BAND_ORDER = {"P0": 0, "P1": 1, "P2": 2}
CLOSED_STATES = frozenset({"resolved", "accepted", "dismissed"})
MAX_STEPS = 20
CHECK_EVERY = timedelta(minutes=15)


class RoadmapError(ValueError):
    """A request the roadmap cannot apply; the message is safe to show."""


class RoadmapStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS improvement_roadmaps (
                roadmap_id TEXT PRIMARY KEY, project_id TEXT NOT NULL UNIQUE, source_plan_id TEXT NOT NULL,
                created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, checked_at TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS improvement_roadmap_cards (
                card_id TEXT PRIMARY KEY, roadmap_id TEXT NOT NULL, lineage_id TEXT NOT NULL, title TEXT NOT NULL,
                why TEXT NOT NULL, band TEXT NOT NULL, effort TEXT NOT NULL, expected_outcome TEXT NOT NULL,
                owner_sub TEXT, column_name TEXT NOT NULL, position REAL NOT NULL, steps_json TEXT NOT NULL,
                evidence_ids_json TEXT NOT NULL, created_at TEXT NOT NULL, moved_at TEXT NOT NULL, moved_by TEXT,
                done_at TEXT, UNIQUE (roadmap_id, lineage_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS improvement_roadmap_evidence (
                roadmap_id TEXT NOT NULL, evidence_id TEXT NOT NULL, source TEXT NOT NULL, title TEXT NOT NULL,
                severity TEXT NOT NULL, score REAL NOT NULL, baseline_json TEXT NOT NULL, state TEXT NOT NULL,
                checked_at TEXT, PRIMARY KEY (roadmap_id, evidence_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS improvement_roadmap_activity (
                id INTEGER PRIMARY KEY AUTOINCREMENT, roadmap_id TEXT NOT NULL, card_id TEXT, actor TEXT NOT NULL,
                action TEXT NOT NULL, note TEXT, created_at TEXT NOT NULL)""")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _log(db: sqlite3.Connection, roadmap_id: str, actor: str, action: str, card_id: str | None = None,
             note: str | None = None) -> None:
        db.execute("INSERT INTO improvement_roadmap_activity (roadmap_id, card_id, actor, action, note, created_at) "
                   "VALUES (?, ?, ?, ?, ?, ?)", (roadmap_id, card_id, actor[:255], action, note, now_iso()))

    # ---- saving a plan --------------------------------------------------------------------------------------------

    def save_from_plan(self, project_id: str, plan: dict[str, Any], tasks: list[dict[str, Any]],
                       evidence: list[dict[str, Any]], *, actor: str) -> dict[str, Any]:
        """Add the plan's tasks the board does not hold yet; return how many were added and kept."""
        now = now_iso()
        cited = {ref for task in tasks for ref in task["evidence_ids"]}
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT roadmap_id FROM improvement_roadmaps WHERE project_id=?", (project_id,)).fetchone()
            roadmap_id = row["roadmap_id"] if row else "irm_" + uuid4().hex
            if row:
                db.execute("UPDATE improvement_roadmaps SET source_plan_id=?, updated_at=? WHERE roadmap_id=?",
                           (plan["plan_id"], now, roadmap_id))
            else:
                db.execute("INSERT INTO improvement_roadmaps (roadmap_id, project_id, source_plan_id, created_by, "
                           "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                           (roadmap_id, project_id, plan["plan_id"], actor[:255], now, now))
            held = {r["lineage_id"] for r in db.execute(
                "SELECT lineage_id FROM improvement_roadmap_cards WHERE roadmap_id=?", (roadmap_id,))}
            last = db.execute("SELECT COALESCE(MAX(position), 0) FROM improvement_roadmap_cards WHERE roadmap_id=? AND "
                              "column_name='todo'", (roadmap_id,)).fetchone()[0]
            added = 0
            for task in tasks:
                if task["status"] == "dropped" or task["lineage_id"] in held:
                    continue
                added += 1
                column = "done" if task["status"] == "done" else "todo"
                card_id = "irc_" + uuid4().hex
                db.execute("""INSERT INTO improvement_roadmap_cards (card_id, roadmap_id, lineage_id, title, why, band,
                    effort, expected_outcome, owner_sub, column_name, position, steps_json, evidence_ids_json,
                    created_at, moved_at, moved_by, done_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (card_id, roadmap_id, task["lineage_id"], task["title"], task["why"], task["band"],
                            task["effort"], task["expected_outcome"], task.get("owner_sub") or task.get("suggested_owner"),
                            column, last + added, json.dumps([{"text": step, "done": False}
                                                              for step in task["steps"][:MAX_STEPS]]),
                            json.dumps(task["evidence_ids"]), now, now, actor[:255], now if column == "done" else None))
                self._log(db, roadmap_id, actor, "added", card_id, task["title"][:160])
            for row in evidence:
                if row["evidence_id"] not in cited:
                    continue
                db.execute("INSERT OR IGNORE INTO improvement_roadmap_evidence (roadmap_id, evidence_id, source, title, "
                           "severity, score, baseline_json, state, checked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (roadmap_id, row["evidence_id"], row["source"], row["title"], row["severity"], row["score"],
                            json.dumps(row["baseline"]), row["state"], row.get("checked_at")))
            self._log(db, roadmap_id, actor, "saved_plan", note=f"{plan['plan_id']} +{added}")
        return {"roadmap_id": roadmap_id, "added": added, "kept": len(held)}

    # ---- reading ----------------------------------------------------------------------------------------------------

    def roadmap(self, project_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM improvement_roadmaps WHERE project_id=?", (project_id,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _card(row: sqlite3.Row) -> dict[str, Any]:
        card = dict(row)
        card["column"] = card.pop("column_name")
        card["steps"] = json.loads(card.pop("steps_json"))
        card["evidence_ids"] = json.loads(card.pop("evidence_ids_json"))
        return card

    def cards(self, roadmap_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM improvement_roadmap_cards WHERE roadmap_id=?", (roadmap_id,)).fetchall()
        cards = [self._card(row) for row in rows]
        cards.sort(key=lambda card: (COLUMNS.index(card["column"]), card["position"], BAND_ORDER.get(card["band"], 9)))
        return cards

    def card(self, project_id: str, card_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT c.* FROM improvement_roadmap_cards c JOIN improvement_roadmaps r "
                             "ON r.roadmap_id=c.roadmap_id WHERE c.card_id=? AND r.project_id=?",
                             (card_id, project_id)).fetchone()
        if row is None:
            raise KeyError(card_id)
        return self._card(row)

    def evidence(self, roadmap_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM improvement_roadmap_evidence WHERE roadmap_id=?", (roadmap_id,)).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["baseline"] = json.loads(item.pop("baseline_json"))
            out.append(item)
        return out

    def activity(self, roadmap_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT card_id, actor, action, note, created_at FROM improvement_roadmap_activity "
                              "WHERE roadmap_id=? ORDER BY id DESC LIMIT ?", (roadmap_id, limit)).fetchall()
        return [dict(row) for row in rows]

    # ---- people's changes -------------------------------------------------------------------------------------------

    def move(self, project_id: str, card_id: str, column: str, *, actor: str, before: str | None = None) -> dict[str, Any]:
        """Put a card in ``column``, just before card ``before`` or at its end."""
        if column not in COLUMNS:
            raise RoadmapError(f"A card goes in one of {', '.join(COLUMNS)}.")
        card = self.card(project_id, card_id)
        with self._connect() as db:
            if before:
                anchor = db.execute("SELECT position FROM improvement_roadmap_cards WHERE card_id=? AND roadmap_id=? "
                                    "AND column_name=?", (before, card["roadmap_id"], column)).fetchone()
                if anchor is None:
                    raise RoadmapError("The card to place it before is not in that column.")
                previous = db.execute("SELECT MAX(position) FROM improvement_roadmap_cards WHERE roadmap_id=? AND "
                                      "column_name=? AND position < ? AND card_id != ?",
                                      (card["roadmap_id"], column, anchor["position"], card_id)).fetchone()[0]
                position = ((previous if previous is not None else anchor["position"] - 1) + anchor["position"]) / 2
            else:
                position = (db.execute("SELECT COALESCE(MAX(position), 0) FROM improvement_roadmap_cards WHERE "
                                       "roadmap_id=? AND column_name=? AND card_id != ?",
                                       (card["roadmap_id"], column, card_id)).fetchone()[0]) + 1
            done_at = (card["done_at"] or now_iso()) if column == "done" else None
            db.execute("UPDATE improvement_roadmap_cards SET column_name=?, position=?, moved_at=?, moved_by=?, done_at=? "
                       "WHERE card_id=?", (column, position, now_iso(), actor[:255], done_at, card_id))
            if column != card["column"]:
                self._log(db, card["roadmap_id"], actor, "moved", card_id, f"{card['column']}->{column}")
        return self.card(project_id, card_id)

    def tick(self, project_id: str, card_id: str, step: int, done: bool, *, actor: str) -> dict[str, Any]:
        card = self.card(project_id, card_id)
        if not 0 <= step < len(card["steps"]):
            raise RoadmapError("That step is not on the card.")
        steps = card["steps"]
        steps[step]["done"] = bool(done)
        with self._connect() as db:
            db.execute("UPDATE improvement_roadmap_cards SET steps_json=? WHERE card_id=?", (json.dumps(steps), card_id))
            self._log(db, card["roadmap_id"], actor, "step_done" if done else "step_undone", card_id, str(step))
        return self.card(project_id, card_id)

    def assign(self, project_id: str, card_id: str, owner_sub: str | None, *, actor: str) -> dict[str, Any]:
        card = self.card(project_id, card_id)
        with self._connect() as db:
            db.execute("UPDATE improvement_roadmap_cards SET owner_sub=? WHERE card_id=?", (owner_sub or None, card_id))
            self._log(db, card["roadmap_id"], actor, "assigned", card_id, owner_sub or None)
        return self.card(project_id, card_id)

    def remove(self, project_id: str, card_id: str, *, actor: str) -> None:
        card = self.card(project_id, card_id)
        with self._connect() as db:
            db.execute("DELETE FROM improvement_roadmap_cards WHERE card_id=?", (card_id,))
            self._log(db, card["roadmap_id"], actor, "removed", card_id, card["title"][:160])

    # ---- the evidence check -----------------------------------------------------------------------------------------

    def set_states(self, roadmap_id: str, states: dict[str, str]) -> None:
        now = now_iso()
        with self._connect() as db:
            db.executemany("UPDATE improvement_roadmap_evidence SET state=?, checked_at=? WHERE roadmap_id=? AND "
                           "evidence_id=?", [(state, now, roadmap_id, ref) for ref, state in states.items()])
            db.execute("UPDATE improvement_roadmaps SET checked_at=? WHERE roadmap_id=?", (now, roadmap_id))


def verification(card: dict[str, Any], evidence: dict[str, dict[str, Any]]) -> str:
    """What the evidence says about a card: verified, still_seen (done but its problem is still there),
    looks_fixed (not done, but every item it cites is closed), or open."""
    states = [evidence[ref]["state"] for ref in card["evidence_ids"] if ref in evidence]
    closed = bool(states) and all(state in CLOSED_STATES for state in states)
    if card["column"] == "done":
        return "verified" if closed else "still_seen"
    return "looks_fixed" if closed else "open"


def progress(cards: list[dict[str, Any]], evidence: dict[str, dict[str, Any]]) -> dict[str, Any]:
    steps = [step for card in cards for step in card["steps"]]
    done = [card for card in cards if card["column"] == "done"]
    return {"cards": len(cards), "todo": sum(card["column"] == "todo" for card in cards),
            "in_progress": sum(card["column"] == "in_progress" for card in cards), "done": len(done),
            "verified": sum(verification(card, evidence) == "verified" for card in done),
            "steps": len(steps), "steps_done": sum(bool(step["done"]) for step in steps),
            "percent": round(100 * len(done) / len(cards)) if cards else 0}


def checked_recently(roadmap: dict[str, Any], now: datetime | None = None) -> bool:
    if not roadmap.get("checked_at"):
        return False
    return (now or datetime.now(timezone.utc)) - parse_time(roadmap["checked_at"]) < CHECK_EVERY
