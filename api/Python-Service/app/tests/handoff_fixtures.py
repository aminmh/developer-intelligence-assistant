"""Shared seeding for handoff tests: real check-in, roadmap and plan stores in one temporary checkins.sqlite."""
import sqlite3

from checkins.plan_store import PlanStore
from checkins.roadmap import RoadmapStore
from checkins.store import CheckInStore
from handoff.items import Stores

NOW = "2026-12-21T00:00:00+00:00"


def seed_items(tmp_path, project="shop", owner="alice"):
    """One open and one resolved check-in, a To do and a Done card, an accepted and a done task, all owned by owner."""
    check_ins = CheckInStore(tmp_path / "checkins.sqlite")
    roadmaps, plans = RoadmapStore(check_ins.path), PlanStore(check_ins.path)
    open_ci = check_ins.create(project, "fp-open", title="Slow checkout", kind="latency", source="rule", severity="high",
                               evidence={}, actor="system", owner_sub=owner)
    done_ci = check_ins.create(project, "fp-done", title="Old error", kind="error", source="rule", severity="low",
                               evidence={}, actor="system", owner_sub=owner)
    check_ins.transition(done_ci["id"], "dismissed", actor="system", reason="noise")
    with sqlite3.connect(check_ins.path) as db:
        db.execute("INSERT INTO improvement_roadmaps VALUES ('rm1', ?, 'p1', 'x', ?, ?, NULL)", (project, NOW, NOW))
        for card_id, column in (("card-todo", "todo"), ("card-done", "done")):
            db.execute("""INSERT INTO improvement_roadmap_cards(card_id, roadmap_id, lineage_id, title, why, band, effort,
                          expected_outcome, owner_sub, column_name, position, steps_json, evidence_ids_json, created_at,
                          moved_at) VALUES(?, 'rm1', ?, ?, 'w', 'P1', 'S', 'o', ?, ?, 1, '[]', '[]', ?, ?)""",
                       (card_id, card_id, f"Card {column}", owner, column, NOW, NOW))
        db.execute("""INSERT INTO improvement_plans VALUES ('p1', ?, 1, 1, '{}', '{}', '{}', 1, 'm', 'remote', 'x',
                      'manual', ?, NULL)""", (project, NOW))
        for task_id, status in (("task-open", "accepted"), ("task-done", "done")):
            db.execute("""INSERT INTO improvement_plan_tasks(task_id, lineage_id, plan_id, position, band, score, title, why,
                          steps_json, evidence_ids_json, owner_sub, effort, expected_outcome, metric, origin, status,
                          status_at) VALUES(?, ?, 'p1', 1, 'P1', 1, ?, 'w', '[]', '[]', ?, 'S', 'o', 'm', 'rule', ?, ?)""",
                       (task_id, task_id, f"Task {status}", owner, status, NOW))
    stores = Stores(check_ins=check_ins, roadmaps=roadmaps, plans=plans)
    return stores, {"check_in": open_ci["id"], "roadmap_card": "card-todo", "plan_task": "task-open"}
