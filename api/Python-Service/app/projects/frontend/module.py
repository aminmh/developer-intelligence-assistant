"""Starts the UI map and API contracts."""
from __future__ import annotations


def start(host) -> None:
    from agent_tools.builtins import register_tools
    from agent_tools.contracts import CONTRACT_TOOLS
    from agent_tools.frontend import FRONTEND_TOOLS
    from agent_tools.linked_api import LINKED_API_TOOLS
    from api_contracts.service import contract_service
    from index import revision_hooks
    from routers.api_contracts import router as contracts_router, upload_router
    from routers.frontend import router as frontend_router

    for router in (contracts_router, upload_router, frontend_router):
        host.app.include_router(router)
    register_tools("frontend", [*CONTRACT_TOOLS, *FRONTEND_TOOLS, *LINKED_API_TOOLS])
    revision_hooks.on_stored("api-contracts", contract_service.on_revision_stored)
    revision_hooks.on_ready("api-contracts", contract_service.on_revision_ready)
    host.on_startup("Continuing interrupted contract reviews", contract_service.reviews.start)
    # URL contract sources with a refresh interval; each source decides whether it is due.
    host.every(300, "Contract URL refresh", _refresh_contracts)


def keep_data() -> None:
    from telemetry.retention import keep_revisions

    keep_revisions("linked-repositories", "The live version, chosen under Linked repositories.", _live_revisions)


def _live_revisions(project_id: str) -> set[str]:
    from projects.linked_versions import kept_revisions

    return kept_revisions(project_id)


def _refresh_contracts() -> None:
    from api_contracts.service import contract_service

    contract_service.refresh_due_urls()
