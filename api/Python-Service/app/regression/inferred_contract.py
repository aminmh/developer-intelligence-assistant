"""A route-level contract inferred from code, for projects with no contract file.

Spec: @.archcore/release/release-gate-gap-handling.spec.md (clauses 1-3, F5); decision:
@.archcore/release/ai-derived-gate-evidence-needs-acceptance-and-never-blocks.adr.md.

When no provider contract has a version on both revisions, each revision's routes (capability
``route_analysis``) become a contract model that ``api_contracts.breaking.classify`` can diff. The
model holds operations only: method and path shape, no parameters, bodies or responses, because
route analysis does not see them. So it catches a removed or re-pathed endpoint, nothing finer.

Path parameter names are normalized (``/users/{id}`` and ``/users/{user}`` are the same operation):
a client builds the URL by position, so renaming a placeholder changes nothing for it.

The gate treats every item from this diff as inferred evidence: it needs a person's acceptance and
never blocks, because the contract was derived from code rather than saved by a person.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

INFERRED_BY = "route_analysis"
_PLACEHOLDER = re.compile(r"\{[^}]*\}|<[^>]*>|:[A-Za-z_][A-Za-z0-9_]*")


def normalize_path(path: str) -> str:
    """``users/{id?}`` → ``/users/{}``: one leading slash, no trailing slash, anonymous placeholders.

    Covers ``{name}``, ``{name?}``, ``{name<\\d+>}`` (Symfony and Laravel), ``<name>`` (Flask) and
    ``:name`` (Express) placeholders.
    """
    text = "/" + str(path or "").strip().strip("/")
    text = _PLACEHOLDER.sub("{}", text)
    return text if text == "/" else text.rstrip("/")


def model_from_routes(routes: Iterable[Any]) -> dict[str, Any]:
    """A contract model (the shape ``classify`` reads) with one operation per method and path."""
    operations: dict[str, dict[str, Any]] = {}
    for route in routes:
        path = normalize_path(getattr(route, "path", "") or "")
        for method in getattr(route, "methods", ()) or ("ANY",):
            key = f"{str(method).upper()} {path}"
            operations.setdefault(key, {
                "method": str(method).upper(), "path": path, "parameters": [], "request_body": None,
                "responses": {}, "deprecated": False,
                "handler": getattr(route, "handler", None), "file": getattr(route, "file", None),
                "line": getattr(route, "line", None)})
    return {"operations": dict(sorted(operations.items())), "schemas": {}}


def revision_routes(revision: Any) -> list[Any]:
    """Every ``route_analysis`` record of one revision, read from its source archive."""
    import io
    import zipfile

    from agent.core.capability import Capability
    from code_quality.framework_evidence import archive_context, collect_capabilities

    archive = revision.archive_loader()
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        names = [info.filename for info in bundle.infolist() if not info.is_dir()]
    with archive_context(archive, names) as context:
        collection = collect_capabilities(context, {Capability.ROUTE_ANALYSIS})[Capability.ROUTE_ANALYSIS]
    return list(getattr(collection, "records", []) or [])


def _unavailable(reason: str) -> dict[str, Any]:
    return {"state": "unavailable", "inferred_by": INFERRED_BY, "reason": reason, "operations": {}, "changes": []}


def infer(base: Any, candidate: Any, *,
          routes: Callable[[Any], list[Any]] = revision_routes) -> dict[str, Any]:
    """The route-level diff between two revisions, or why it could not be made.

    ``state`` is ``done`` with ``changes`` (``classify`` items), or ``unavailable`` with a ``reason``.
    """
    from api_contracts.breaking import classify

    try:
        base_routes, candidate_routes = routes(base), routes(candidate)
    except Exception as exc:  # noqa: BLE001 — a gap to report, not a failed check
        logger.warning("inferred_contract_routes_failed error_type=%s", type(exc).__name__)
        return _unavailable("Routes could not be read from the revisions.")
    if not base_routes and not candidate_routes:
        return _unavailable("Route analysis found no routes; no framework plugin recognizes this project's routes.")
    old, new = model_from_routes(base_routes), model_from_routes(candidate_routes)
    return {"state": "done", "inferred_by": INFERRED_BY, "reason": "",
            "operations": {"base": len(old["operations"]), "candidate": len(new["operations"])},
            "changes": classify(old, new)}
