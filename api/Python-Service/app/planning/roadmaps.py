"""Comparing an imported roadmap with the stored one, and applying it once an operator confirmed the items
(.archcore/planning/planning.spec.md clauses 1 and 2)."""
from __future__ import annotations

import json
from typing import Any

from planning.store import Conflict, PlanningStore, insert, new_id, now_iso

COMPARED = ("title", "detail", "status", "owner", "goal", "start_on", "due_on", "size", "priority", "jira_key", "section")
MAX_ITEMS_PER_PROJECT = 4_000


class RoadmapError(ValueError):
    """The roadmap cannot be applied as sent; the message says what to do."""


def _plain(text: str) -> str:
    return " ".join(text.casefold().split())


def item_key(item: dict[str, Any]) -> str:
    """What makes two rows the same item in two versions of a roadmap: its Jira key, its own id, or else its title."""
    if item.get("jira_key"):
        return f"jira:{item['jira_key']}"
    if item.get("reference"):
        return f"ref:{_plain(item['reference'])}"
    return f"title:{_plain(item['title'])}"


def keyed(items: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Items by key, in order. The second of two equal keys is left out and named."""
    found: dict[str, dict[str, Any]] = {}
    repeated = []
    for item in items:
        key = item_key(item)
        if key in found:
            repeated.append(item["title"])
        else:
            found[key] = item
    return found, repeated


def current_items(store: PlanningStore, project_id: str, roadmap_id: str) -> list[dict[str, Any]]:
    goals = {row["goal_id"]: row["title"] for row in store.rows("planning_goals", project_id)}
    return [row | {"goal": goals.get(row["goal_id"], "")} for row in store.rows("planning_items", project_id, "position")
            if row["roadmap_id"] == roadmap_id]


def roadmap(store: PlanningStore, project_id: str, roadmap_id: str) -> dict[str, Any]:
    found = next((row for row in store.rows("planning_roadmaps", project_id) if row["roadmap_id"] == roadmap_id), None)
    if found is None:
        raise KeyError(roadmap_id)
    return found


def compare(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> dict[str, Any]:
    """Added, changed (with the old and new value of each field) and removed items."""
    before, after = keyed(old)[0], keyed(new)[0]
    changed = []
    for key, item in after.items():
        if key in before:
            fields = {name: [before[key].get(name) or "", item.get(name) or ""] for name in COMPARED
                      if _same(before[key].get(name)) != _same(item.get(name))}
            if fields:
                changed.append({"title": item["title"], "fields": fields})
    return {"added": [item["title"] for key, item in after.items() if key not in before], "changed": changed,
            "removed": [item["title"] for key, item in before.items() if key not in after]}


def _same(value: Any) -> str:
    return " ".join(str(value or "").split())


def new_goals(store: PlanningStore, project_id: str, items: list[dict[str, Any]]) -> list[str]:
    """Goals the file names that Planning does not have yet; applying the file adds them."""
    known = {_plain(row["title"]) for row in store.rows("planning_goals", project_id) if row["kind"] == "goal"}
    return list({_plain(item["goal"]): item["goal"] for item in items if item.get("goal") and _plain(item["goal"]) not in known}.values())


def apply(store: PlanningStore, project_id: str, items: list[dict[str, Any]], *, roadmap_id: str | None, version: int,
          name: str, filename: str, actor: str, layout: dict[str, Any] | None = None) -> dict[str, Any]:
    """Store the confirmed items as this roadmap's next version. ``version`` is the one the operator compared with;
    ``layout`` is how the columns were read, for the next version."""
    found, _repeated = keyed(items)
    if not found:
        raise RoadmapError("Choose at least one item to import.")
    now = now_iso()
    with store.connect() as db:
        if roadmap_id:
            row = db.execute("SELECT version FROM planning_roadmaps WHERE project_id=? AND roadmap_id=?", (project_id, roadmap_id)).fetchone()
            if row is None:
                raise KeyError(roadmap_id)
            if row["version"] != version:
                raise Conflict("Someone imported this roadmap in the meantime. Upload the file again to compare it with the new version.")
            db.execute("UPDATE planning_roadmaps SET version=version+1, name=?, filename=?, layout_json=?, imported_by=?, imported_at=? WHERE roadmap_id=?",
                       (name, filename, json.dumps(layout or {}), actor, now, roadmap_id))
        else:
            roadmap_id = new_id("prm")
            insert(db, "planning_roadmaps", {"roadmap_id": roadmap_id, "project_id": project_id, "name": name, "filename": filename,
                                             "version": 1, "layout_json": json.dumps(layout or {}), "imported_by": actor, "imported_at": now})
        goals = {_plain(row["title"]): row["goal_id"] for row in
                 db.execute("SELECT goal_id, title FROM planning_goals WHERE project_id=? AND kind='goal'", (project_id,))}
        for item in found.values():
            if item.get("goal") and _plain(item["goal"]) not in goals:
                goals[_plain(item["goal"])] = goal_id = new_id("pgl")
                insert(db, "planning_goals", {"goal_id": goal_id, "project_id": project_id, "kind": "goal", "title": item["goal"],
                                              "importance": "medium", "created_by": actor, "created_at": now})
        ids = {row["item_key"]: row["item_id"] for row in
               db.execute("SELECT item_key, item_id FROM planning_items WHERE roadmap_id=?", (roadmap_id,))}
        db.execute("DELETE FROM planning_items WHERE roadmap_id=?", (roadmap_id,))
        for position, (key, item) in enumerate(found.items()):
            # An item keeps its id across versions, so decisions and confirmed goal links still point to it.
            insert(db, "planning_items", {
                "item_id": ids.get(key) or new_id("pit"), "project_id": project_id, "roadmap_id": roadmap_id, "item_key": key,
                **{field: item.get(field) or "" for field in ("title", "detail", "owner", "reference", "section")},
                "status": item["status"], "goal_id": goals.get(_plain(item.get("goal") or "")),
                **{field: item.get(field) or None for field in ("start_on", "due_on", "size", "priority", "jira_key")},
                "position": position, "updated_at": now})
        if db.execute("SELECT count(*) FROM planning_items WHERE project_id=?", (project_id,)).fetchone()[0] > MAX_ITEMS_PER_PROJECT:
            raise RoadmapError(f"A project can hold {MAX_ITEMS_PER_PROJECT} roadmap items. Delete an old roadmap first.")
        return dict(db.execute("SELECT * FROM planning_roadmaps WHERE roadmap_id=?", (roadmap_id,)).fetchone())


def delete(store: PlanningStore, project_id: str, roadmap_id: str) -> None:
    with store.connect() as db:
        if not db.execute("DELETE FROM planning_roadmaps WHERE project_id=? AND roadmap_id=?", (project_id, roadmap_id)).rowcount:
            raise KeyError(roadmap_id)
        db.execute("DELETE FROM planning_items WHERE project_id=? AND roadmap_id=?", (project_id, roadmap_id))
