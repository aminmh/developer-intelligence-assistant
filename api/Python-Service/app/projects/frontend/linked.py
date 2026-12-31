"""The projects on the other side of a project's API, and how well each pair matches.

A pair comes from an API contract or from a link an operator set. The web server drops the projects the caller cannot
read. Spec: @.archcore/linked-repositories/linked-repositories.spec.md
"""

from __future__ import annotations

from typing import Any

from projects.api_paths import partners
from projects.frontend.handlers import assumed_prefix, back_ends, match_handlers, request_method
from projects.frontend.linked_code import FOUND_BY_AI, LinkedCode, LinkedCodeUnavailable


def linked_projects(project_id: str, store: Any = None) -> list[dict[str, Any]]:
    """Each other project once per role it has: ``provider`` (this project calls it) or ``consumer`` (it calls this one).
    ``removable`` is true when an operator set a link, which a contract may repeat."""
    if store is None:
        from api_contracts.store import default_store
        store = default_store()
    found = {("provider", other): matched_by for other, matched_by in back_ends(project_id, store)}
    for partner in partners(project_id, store):
        if partner.role == "consumer":
            found.setdefault(("consumer", partner.project_id), partner.matched_by)
    for source in store.list_sources(project_id=project_id):         # the owner of a contract need not be attached to it
        for attachment in store.list_attachments(source_id=source["source_id"]):
            if attachment["role"] == "consumer" and attachment["project_id"] != project_id:
                found.setdefault(("consumer", attachment["project_id"]), "contract owner")
    links = {("provider", link["provider_project_id"]) if link["consumer_project_id"] == project_id
             else ("consumer", link["consumer_project_id"]) for link in store.links(project_id)}
    return [{"project_id": other, "role": role, "matched_by": matched_by, "removable": (role, other) in links}
            for (role, other), matched_by in sorted(found.items())]


def match_summary(consumer: str, provider: str, *, store: Any = None, code: LinkedCode | None = None) -> dict[str, Any]:
    """How many of the consumer's requests a route of the provider answers, or the ``reason`` it cannot be told."""
    if store is None:
        from api_contracts.store import default_store
        store = default_store()
    if provider not in {row["project_id"] for row in linked_projects(consumer, store) if row["role"] == "provider"}:
        raise ValueError("These projects are not linked.")
    code = code or LinkedCode()
    summary: dict[str, Any] = {"consumer_project_id": consumer, "provider_project_id": provider, "available": False}
    try:
        front = code.ui_maps(consumer)
    except LinkedCodeUnavailable as exc:
        return {**summary, "reason": str(exc), "unread_project_id": consumer}
    calls = [call for ui_map in front["maps"] for call in ui_map["http_calls"]]
    requests = sorted({(request_method(call), call["url"]) for call in calls if call.get("url")})
    summary |= {"requests": len(requests), "unresolved_requests": sum(not call.get("url") for call in calls),
                "consumer_revision_id": front["revision_id"]}
    try:
        back = code.routes(provider)
    except LinkedCodeUnavailable as exc:
        return {**summary, "reason": str(exc), "unread_project_id": provider}
    prefix = assumed_prefix(requests, back["routes"])
    answers = [found for method, url in requests if (found := match_handlers(method, url, back["routes"], prefix=prefix))]
    possible = sum(all(item.get("possible") for item in found) for found in answers)
    return {**summary, "available": True, "matched": len(answers) - possible, "possible": possible, "routes": len(back["routes"]),
            "found_by_ai": any(item["found_by"] == FOUND_BY_AI for item in [*front["maps"], *back["routes"]]),
            "provider_revision_id": back["revision_id"], "provider_commit_sha": back["commit_sha"]}
