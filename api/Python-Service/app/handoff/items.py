"""Open items a member owns: check-ins, roadmap cards outside Done and open plan tasks
(@.archcore/project-handoff/project-handoff-and-re-entry.spec.md, clauses 11, 22, 23 and 28).

Owners change only through each item's own store, so its activity log records who moved what.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from modules.registry import require_on

KINDS = ("check_in", "roadmap_card", "plan_task")
_CLOSED_CHECK_INS = frozenset({"resolved", "dismissed"})
_CLOSED_TASKS = frozenset({"done", "dropped"})


@dataclass
class Stores:
    """The check-in, roadmap and plan stores; all live in ``checkins.sqlite``."""

    check_ins: Any = None
    roadmaps: Any = None
    plans: Any = None
    _ready: bool = field(default=False, repr=False)

    def ready(self) -> "Stores":
        if not self._ready:
            require_on("check-ins")
            from checkins.plan_store import PlanStore
            from checkins.roadmap import RoadmapStore
            from checkins.store import CheckInStore

            self.check_ins = self.check_ins or CheckInStore()
            self.roadmaps = self.roadmaps or RoadmapStore(self.check_ins.path)
            self.plans = self.plans or PlanStore(self.check_ins.path)
            self._ready = True
        return self


def open_items(stores: Stores, project_id: str, owner_sub: str | None = None) -> list[dict[str, Any]]:
    """Open items of the project, of one owner when given, each ``{kind, id, title, status, owner_sub}``."""
    stores = stores.ready()
    items: list[dict[str, Any]] = []
    for row in stores.check_ins.list(project_id=project_id, owner_sub=owner_sub, limit=1000):
        if row["status"] not in _CLOSED_CHECK_INS and row.get("owner_sub"):
            items.append({"kind": "check_in", "id": row["id"], "title": row["title"], "status": row["status"],
                          "owner_sub": row["owner_sub"]})
    roadmap = stores.roadmaps.roadmap(project_id)
    if roadmap:
        for card in stores.roadmaps.cards(roadmap["roadmap_id"]):
            if card["column"] != "done" and card.get("owner_sub") and owner_sub in (None, card["owner_sub"]):
                items.append({"kind": "roadmap_card", "id": card["card_id"], "title": card.get("title") or card["card_id"],
                              "status": card["column"], "owner_sub": card["owner_sub"]})
    plan = stores.plans.current(project_id)
    if plan:
        for task in stores.plans.tasks(plan["plan_id"]):
            if task["status"] not in _CLOSED_TASKS and task.get("owner_sub") and owner_sub in (None, task["owner_sub"]):
                items.append({"kind": "plan_task", "id": task["task_id"], "title": task.get("title") or task["task_id"],
                              "status": task["status"], "owner_sub": task["owner_sub"]})
    return items


def owner_of(stores: Stores, project_id: str, kind: str, item_id: str) -> str | None:
    """The item's current owner; KeyError when it is not an item of the project."""
    stores = stores.ready()
    if kind == "check_in":
        row = stores.check_ins.get(item_id)
        if row["project_id"] != project_id:
            raise KeyError(item_id)
        return row.get("owner_sub")
    if kind == "roadmap_card":
        return stores.roadmaps.card(project_id, item_id).get("owner_sub")
    if kind == "plan_task":
        return stores.plans.task(project_id, item_id).get("owner_sub")
    raise KeyError(kind)


def set_owner(stores: Stores, project_id: str, kind: str, item_id: str, owner_sub: str, *, actor: str) -> None:
    stores = stores.ready()
    if kind == "check_in":
        stores.check_ins.update(item_id, actor=actor, owner_sub=owner_sub)
    elif kind == "roadmap_card":
        stores.roadmaps.assign(project_id, item_id, owner_sub, actor=actor)
    elif kind == "plan_task":
        stores.plans.assign_task(project_id, item_id, owner_sub, actor=actor)
    else:
        raise KeyError(kind)
