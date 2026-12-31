"""A route-level contract inferred from code, for projects with no contract file.

Spec: @.archcore/release/release-gate-gap-handling.spec.md (clauses 1-3, F5); decision:
@.archcore/release/ai-derived-gate-evidence-needs-acceptance-and-never-blocks.adr.md.

When no provider contract has a version on both revisions, each revision's routes (capability
``route_analysis``) become a contract model that ``projects.contract_breaks.classify`` can diff. The
model holds operations only: method and path shape, no parameters, bodies or responses, because
route analysis does not see them. So it catches a removed or re-pathed endpoint, nothing finer.

Path parameter names are normalized (``/users/{id}`` and ``/users/{user}`` are the same operation):
a client builds the URL by position, so renaming a placeholder changes nothing for it.

Every item from this diff is inferred evidence: it needs a person's review and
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


def revision_routes(base: Any, candidate: Any) -> list[tuple[list[Any], list[Any]]]:
    """The ``route_analysis`` records of both revisions, for each application the change touches: a route that moves
    from one application to another is gone from the first."""
    from contextlib import ExitStack

    from agent.core.capability import Capability
    from agent.core.evidence import collect_capabilities
    from regression.changed_apps import changed_apps, from_root, open_apps, sha_of

    archives = base.archive_loader(), candidate.archive_loader()
    apps = changed_apps(*archives)
    with ExitStack() as stack:
        sides = [stack.enter_context(open_apps(archive, apps, sha_of(revision))) for archive, revision in zip(archives, (base, candidate))]
        return [tuple([from_root(route, folder) for route in collect_capabilities(side[folder], {Capability.ROUTE_ANALYSIS})[
            Capability.ROUTE_ANALYSIS].records] for side in sides) for folder in apps.folders]


def _unavailable(reason: str) -> dict[str, Any]:
    return {"state": "unavailable", "inferred_by": INFERRED_BY, "reason": reason, "operations": {}, "changes": []}


def infer(base: Any, candidate: Any, *, routes: Callable[[Any], list[Any]] | None = None) -> dict[str, Any]:
    """The route-level diff between two revisions, or why it could not be made.

    ``state`` is ``done`` with ``changes`` (``classify`` items), or ``unavailable`` with a ``reason``.
    """
    from projects.contract_breaks import classify

    try:
        apps = [(routes(base), routes(candidate))] if routes else revision_routes(base, candidate)
    except Exception as exc:  # noqa: BLE001 — a gap to report, not a failed check
        logger.warning("inferred_contract_routes_failed error_type=%s", type(exc).__name__)
        return _unavailable("Routes could not be read from the revisions.")
    if not any(old or new for old, new in apps):
        return _unavailable("Route analysis found no routes; no framework plugin recognizes this project's routes.")
    models = [(model_from_routes(old), model_from_routes(new)) for old, new in apps]
    return {"state": "done", "inferred_by": INFERRED_BY, "reason": "",
            "operations": {"base": sum(len(old["operations"]) for old, _new in models),
                           "candidate": sum(len(new["operations"]) for _old, new in models)},
            "changes": [item for old, new in models for item in classify(old, new)]}
