"""Starts Database schema: drafts, migrations and the evaluation of schema questions."""
from __future__ import annotations


def start(host) -> None:
    from analysis.schema_draft_routes import router as draft_router
    from routers.evaluator import router as evaluator_router

    host.app.include_router(evaluator_router)
    host.app.include_router(draft_router)
