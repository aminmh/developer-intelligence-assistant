"""HTTP routes a back-end project declares, read statically from a revision's PHP facts.

Plan: @.archcore/frontend-assist/frontend-developer-assistance.plan.md (Phase 4, task 21).

Used to compare a provider project with its API contract. Two frameworks are
covered, each through its framework plugin's route reader over the PHP facts
export (spec: language-fact-producers, rule 1 — no PHP source is read here):
Laravel (``routes/*.php`` as Laravel loads them) and Symfony (``#[Route]``
attributes, ``@Route`` annotations, and YAML route files). Nothing is
executed, so routes registered at run time (packages, loops over variables)
are not seen; the result says which framework was read.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
MAX_ROUTES = 5000
ANY_METHOD = "ANY"
# Symfony inline requirements and defaults inside route placeholders: `{id<\d+>}`, `{page?1}`.
_PLACEHOLDER = re.compile(r"\{(\w+)(?:<[^>]*>)?(?:\?[^}]*)?\}")
_UNRESOLVED = "{unresolved}"


def _composer(root: Path) -> dict[str, Any]:
    try:
        data = json.loads((root / "composer.json").read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    return {**(data.get("require") or {}), **(data.get("require-dev") or {})} if isinstance(data, dict) else {}


def find_backend(root: Path) -> tuple[Path, str] | None:
    """The folder that holds a Laravel or Symfony application, and which one it is."""
    candidates = [root, *sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "__")))]
    for base in candidates:
        packages = _composer(base)
        if "laravel/framework" in packages:
            return base, "laravel"
        if any(name.startswith("symfony/") for name in packages):
            return base, "symfony"
    return None


def _facts(root: Path) -> Any:
    from agent.core.facts import facts_for_workspace

    return facts_for_workspace(root)


# ── Laravel ──────────────────────────────────────────────────────────────────

_NO_HANDLER = {"view", "redirect", "permanentRedirect"}


def _laravel_routes(root: Path, on_facts: Any = None) -> list[dict[str, Any]] | None:
    """Routes from the Laravel plugin's facts reader; None when PHP facts are unavailable.

    Facts come from the PHP parser (decision: framework-knowledge-lives-in-plugins-over-language-facts),
    so ``use … as Alias`` imports, group files and ``withRouting`` resolve as Laravel loads them.
    """
    from agent.core.revision import RevisionContext
    from agent.plugins.frameworks.laravel.routes_from_facts import provide_routes

    facts = _facts(root)
    if facts is None:
        return None
    if on_facts is not None:
        on_facts(facts)
    records = provide_routes(RevisionContext.from_directory(root), facts)
    routes = []
    for record in records:
        if record.handler is None and _is_view_or_redirect(facts, record):
            continue
        owner, _, method_name = (record.handler or "").partition("::")
        action = (owner if method_name in ("", "__invoke") else f"{owner}@{method_name}") if record.handler else "closure"
        for method in record.methods:
            if method in ("OPTIONS", "HEAD"):
                continue
            routes.append({"method": ANY_METHOD if method == "ANY" else method, "path": record.path or "/",
                           "action": action, "file": record.file, "line": record.line or None,
                           "api": record.file.endswith("routes/api.php") or "api" in record.middleware,
                           **({"load": "assumed"} if record.load == "assumed" else {})})
    return routes


def _is_view_or_redirect(facts: Any, record: Any) -> bool:
    """``Route::view`` / ``Route::redirect`` serve no handler code: the route step at its line names one."""
    from agent.core.facts import short_name

    for call, _file in facts.calls(record.file):
        if call.get("kind") != "static" or short_name(call.get("class")) != "Route":
            continue                                       # `view('home')` inside a closure is not a route step
        for step in [call, *(call.get("chain") or [])]:
            if step.get("name") in _NO_HANDLER and int(step.get("line") or call.get("line") or 0) == record.line:
                return True
    return False


# ── Symfony ──────────────────────────────────────────────────────────────────

def _normalize_placeholders(path: str) -> str:
    return _PLACEHOLDER.sub(r"{\1}", path)


def _symfony_routes(root: Path, on_facts: Any = None) -> list[dict[str, Any]] | None:
    """Routes from the Symfony plugin's facts reader; None when PHP facts are unavailable."""
    from agent.core.facts import short_name
    from agent.core.revision import RevisionContext
    from agent.plugins.frameworks.symfony.routes import provide_routes

    facts = _facts(root)
    if facts is None:
        return None
    if on_facts is not None:
        on_facts(facts)
    routes = []
    for record in provide_routes(RevisionContext.from_directory(root), facts):
        if _UNRESOLVED in record.path:
            continue                                       # built at run time: its address cannot be known
        owner, _, action = (record.handler or "").partition("::")
        if record.file.endswith(".php") and action:
            label = f"{short_name(owner)}::{action}"
        else:
            label = record.handler or record.name or ""
        routes.extend({"method": method, "path": _normalize_placeholders(record.path), "action": label,
                       "file": record.file, "line": record.line if record.file.endswith(".php") else None,
                       "api": False} for method in record.methods)
    return routes


_PHP_READERS = {"laravel": _laravel_routes, "symfony": _symfony_routes}   # these also hand out the PHP facts


# ── entry points ─────────────────────────────────────────────────────────────

def _assumed_note(routes: list[dict[str, Any]]) -> str | None:
    """What is not known about routes whose file nothing DIA can follow loads."""
    files = sorted({route["file"] for route in routes if route.get("load") == "assumed"})
    if not files:
        return None
    named = ", ".join(files[:5]) + (f" and {len(files) - 5} more" if len(files) > 5 else "")
    return (f"How the application loads {named} could not be followed. The routes there were read as written: a prefix or "
            "middleware added where the file is loaded is missing.")


def _plugin_routes(root: Path) -> dict[str, Any] | None:
    """Routes from any framework plugin that provides ``route_analysis`` (Python frameworks today), read
    through the registry so no framework is named here; None when no such plugin detects the project."""
    try:
        from agent import default_registry
        from agent.core.capability import Capability
        from agent.core.revision import RevisionContext

        context = RevisionContext.from_directory(root)
        collection = default_registry().collect(Capability.ROUTE_ANALYSIS, context)
    except Exception:  # noqa: BLE001 — the caller reports that no routes were read
        return None
    if not collection.providers:
        return None
    notes = [gap["reason"] for gap in collection.gaps] + _python_notes(context)
    return {"framework": "+".join(collection.providers), "routes": _records_as_routes(collection.records), "notes": notes,
            "root": str(context.root)}


def _reader_routes(base: Path, reader: str) -> dict[str, Any]:
    """Routes of the application in ``base`` from one named framework plugin; its own detection is not asked."""
    from agent import default_registry
    from agent.core.capability import Capability
    from agent.core.revision import RevisionContext
    from agent.interfaces.capabilities import CapabilityUnavailable

    context = RevisionContext.from_directory(base, exact=True)
    try:
        records = default_registry().framework(reader).provide(Capability.ROUTE_ANALYSIS, context)
        routes, notes = _records_as_routes(records), _python_notes(context)
    except CapabilityUnavailable as exc:
        routes, notes = [], [str(exc)]
    except Exception:  # noqa: BLE001 — a failing reader is a reason to show, never fatal
        logger.warning("route reader failed: %s", reader, exc_info=True)
        routes, notes = [], [f"The {reader} reader failed on this project, so its routes could not be read."]
    return {"framework": reader, "routes": routes, "notes": notes, "root": str(base)}


def _records_as_routes(records: Any) -> list[dict[str, Any]]:
    routes = []
    for record in records:
        # A function handler has no ``Class::method`` form; the prefix tells the impact engine it is one.
        # ``symbol`` is the code graph's name where the display name differs (JavaScript modules).
        target = getattr(record, "symbol", None) or record.handler
        action = (target if "::" in target else f"function:{target}") if target else "closure"
        for method in record.methods:
            if method in ("OPTIONS", "HEAD") and len(record.methods) > 1:
                continue
            routes.append({"method": method, "path": record.path or "/", "action": action, "file": record.file,
                           "line": record.line or None, "api": "/api" in record.path})
    return routes


def _python_notes(context: Any) -> list[str]:
    facts = context.facts("python")
    if facts is None or not facts.errors:
        return []
    return [f"{len(facts.errors)} Python file(s) did not parse, so routes in them were not read (first: {facts.errors[0][0]})."]


def backend_routes(root: str | Path, *, on_facts: Any = None, application: tuple[str, str] | None = None) -> dict[str, Any]:
    """``{"framework", "routes", "notes", "root"}`` for the back-end application under ``root``. ``on_facts`` receives
    the PHP facts the routes were read from, so a caller that needs both does not export them twice. ``application`` is a
    decided (folder, reader); without it the application is searched for."""
    if application is None:
        found = find_backend(Path(root))
    else:
        from projects.stack.evidence import manifest_folder

        base, reader = Path(root) / manifest_folder(Path(root), application[0]), application[1]
        found = (base, reader) if reader in _PHP_READERS else None
    if found is None:
        result = _plugin_routes(Path(root)) if application is None else _reader_routes(base, reader)
        if result is None:
            return {"framework": None, "routes": [],
                    "notes": ["No supported back-end application was found, so the project's routes could not be read."]}
        unique: dict[tuple[str, str], dict[str, Any]] = {}
        for route in result["routes"]:
            unique.setdefault((route["method"], route["path"]), route)
        result["routes"] = sorted(unique.values(), key=lambda route: (route["path"], route["method"]))[:MAX_ROUTES]
        if not result["routes"]:
            result["notes"].append("No routes were found in the project's route declarations.")
        return result
    base, framework = found
    notes: list[str] = []
    found_routes = _PHP_READERS[framework](base, on_facts)
    if found_routes is None:
        notes.append("PHP facts could not be exported for this project, so its routes could not be read.")
    routes = found_routes or []
    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for route in routes:
        unique.setdefault((route["method"], route["path"]), route)
    routes = sorted(unique.values(), key=lambda route: (route["path"], route["method"]))[:MAX_ROUTES]
    if not routes:
        notes.append("No routes were found in the project's route files.")
    if note := _assumed_note(routes):
        notes.append(note)
    # ``root`` is the application folder the route files are relative to; code drift reads handlers from it.
    return {"framework": framework, "routes": routes, "notes": notes, "root": str(base)}


class RoutesUnavailable(LookupError):
    """There is no revision source to read routes from; the message is safe to show."""


def routes_for_revision(project_id: str, revision_id: str | None = None, *, registry: Any = None,
                        source_resolver: Any = None) -> dict[str, Any]:
    """Routes of ``revision_id`` (default: the project's newest ready revision)."""
    from agent_tools.types import ToolCallRejected, ToolContext

    if registry is None:
        from telemetry.registry import default_registry
        registry = default_registry()
    if source_resolver is None:
        from agent_tools.source import resolve_source as source_resolver
    revision = (registry.get_by_revision_id(project_id, revision_id) if revision_id
                else registry.latest_ready(project_id))
    if not revision or revision.get("state") != "ready":
        from telemetry.registry import no_revision_reason
        raise RoutesUnavailable(no_revision_reason(registry, project_id))
    try:
        source = source_resolver(ToolContext(workflow="chat", project_id=project_id, revision_id=revision["revision_id"]))
    except ToolCallRejected as exc:
        raise RoutesUnavailable(exc.message) from exc
    return {"project_id": project_id, "revision_id": revision["revision_id"], **backend_routes(source.path)}
