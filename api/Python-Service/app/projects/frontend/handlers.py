"""The back-end code that answers a front-end project's requests.

Each request address of the UI map is matched with the routes of the back end the project talks to, and each route
with the controller method (or function) that handles it. Spec: @.archcore/frontend-assist/request-handlers.spec.md
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from projects.api_paths import is_parameter, partners, path_matches, path_segments, route_fit

ROUTES_VERSION = 2                                     # raise when the stored route shape or the handler lookup changes
MAX_POSSIBLE = 3
_OPTIONAL = re.compile(r"/\{[^{}/]+\?\}$")
_building: dict[str, threading.Lock] = {}
_building_guard = threading.Lock()


# ── which back ends ──────────────────────────────────────────────────────────

def back_ends(project_id: str, store: Any) -> list[tuple[str, str]]:
    """(project, how it was found) of each back end: a provider of a contract this project uses, a linked provider, or
    the project that owns such a contract without being attached to it."""
    found = {partner.project_id: partner.matched_by for partner in partners(project_id, store) if partner.role == "provider"}
    for attachment in store.list_attachments(project_id=project_id):
        if attachment["role"] == "consumer":
            owner = store.get_source(attachment["source_id"]).get("project_id")
            if owner and owner != project_id:
                found.setdefault(owner, "contract owner")
    return sorted(found.items())


# ── routes with their handlers ───────────────────────────────────────────────

def _method_of(facts: Any, owner: str, name: str) -> tuple[str, int, str] | None:
    """(file, line, class) of a method: in the class, its traits, then its parents and theirs."""
    seen: set[str] = set()

    def in_class(fqn: str) -> tuple[str, int, str] | None:
        if fqn in seen:
            return None
        seen.add(fqn)
        cls, file = facts.class_(fqn), facts.file_of(fqn)
        if cls is None or file is None:
            return None
        for method in cls.get("methods") or []:
            if str(method.get("name", "")).lower() == name.lower():      # PHP method names ignore case
                return file["path"], method.get("name_line") or method.get("line"), fqn
        for trait in cls.get("traits") or []:
            found = in_class(str(trait).lstrip("\\"))
            if found:
                return found
        return None

    for fqn in [owner, *facts.ancestors(owner)]:
        found = in_class(fqn)
        if found:
            return found
    return None


def _handler(route: dict[str, Any], facts: Any) -> dict[str, Any]:
    """How the page names a route's handler, and where it is: ``file`` is None when it is not in the project. ``symbols`` are
    the names telemetry can know it by: of the route's class, and of the class or trait that has the method."""
    action = str(route.get("action") or "")
    if action.startswith("function:"):
        name = action.removeprefix("function:")
        return {"handler": name, "file": route.get("file"), "line": route.get("line"), "symbols": [name]}
    if not action or action == "closure":
        return {"handler": "closure", "file": route.get("file"), "line": route.get("line"), "symbols": []}
    owner, separator, name = action.partition("@") if "@" in action else action.partition("::")
    owner, name = owner.lstrip("\\"), name or "__invoke"
    label = owner.rsplit("\\", 1)[-1] + (f"{separator}{name}" if separator else "")
    if facts is None:
        return {"handler": label, "file": None, "line": None, "symbols": [f"{owner}::{name}"]}
    if facts.class_(owner) is None and "\\" not in owner:       # Symfony names the class of an attribute by its short name
        entry = facts.file(str(route.get("file") or ""))
        owner = next((cls["fqn"] for cls in (entry or {}).get("classes") or [] if cls.get("name") == owner), owner)
    place = _method_of(facts, owner, name)
    symbols = list(dict.fromkeys([f"{owner}::{name}", *([f"{place[2]}::{name}"] if place else [])]))
    if place is None:                                            # a package's method: the class itself, when it is here
        cls, file = facts.class_(owner), facts.file_of(owner)
        place = (file["path"], cls.get("line")) if cls and file else (None, None)
    return {"handler": label, "file": place[0], "line": place[1], "symbols": symbols}


def handled_routes(root: str | Path) -> dict[str, Any]:
    """Routes of the back end under ``root``, each with its handler; files are relative to ``root``."""
    from projects.backend_routes import backend_routes

    found: dict[str, Any] = {}
    result = backend_routes(root, on_facts=lambda facts: found.update(facts=facts))
    base = os.path.relpath(result.get("root") or root, root)
    prefix = "" if base in (".", "") or base.startswith("..") else f"{Path(base).as_posix()}/"
    routes = []
    for route in result["routes"]:
        handler = _handler(route, found.get("facts"))
        declared = f"{prefix}{route['file']}" + (f":{route['line']}" if route.get("line") else "") if route.get("file") else None
        routes.append({"method": route["method"], "path": route["path"], **handler,
                       "file": f"{prefix}{handler['file']}" if handler["file"] else None, "declared": declared})
    return {"framework": result["framework"], "routes": routes, "notes": result["notes"]}


def routes_of(project_id: str, *, registry: Any, source_resolver: Any, cache_dir: Path) -> dict[str, Any]:
    """:func:`handled_routes` of the project's newest ready revision, kept per source: reading PHP facts is slow."""
    from agent_tools.types import ToolCallRejected, ToolContext
    from projects.backend_routes import RoutesUnavailable

    revision = registry.latest_ready(project_id)
    if not revision or revision.get("state") != "ready":
        raise RoutesUnavailable("It has no indexed revision yet.")
    try:
        source = source_resolver(ToolContext(workflow="chat", project_id=project_id, revision_id=revision["revision_id"]))
    except ToolCallRejected as exc:
        raise RoutesUnavailable(exc.message) from exc
    checksum = source.archive_sha256 or revision.get("source_archive_sha256") or ""
    key = hashlib.sha256(checksum.encode()).hexdigest()[:32]
    cache = cache_dir / f"handlers-{key}-v{ROUTES_VERSION}.json"
    with _building_guard:
        lock = _building.setdefault(key, threading.Lock())
    with lock:                                                   # a second reader waits for the first one's result
        stored = None
        if checksum and cache.is_file():
            try:
                stored = json.loads(cache.read_text())
            except (OSError, ValueError):
                stored = None
        if stored is None:
            stored = handled_routes(source.path)
            if checksum and stored["routes"]:                     # an empty answer may be a parser that was not available
                temporary = cache.with_suffix(f".{os.getpid()}.tmp")
                temporary.write_text(json.dumps(stored, separators=(",", ":")))
                os.replace(temporary, cache)
    return {**stored, "revision_id": revision["revision_id"], "commit_sha": revision.get("commit_sha")}


# ── matching ─────────────────────────────────────────────────────────────────

def _variants(path: str) -> list[str]:
    """A route's path, and the path without its optional last parameters (`/orders/{id?}` also answers `/orders`)."""
    found = [path.replace("?}", "}")]
    while _OPTIONAL.search(path):
        path = _OPTIONAL.sub("", path)
        found.append(path.replace("?}", "}") or "/")
    return found


def _certain(address: str, template: str) -> bool:
    """False when a value the front end fills in stands where the route has fixed text: it may be any such route."""
    mine, theirs = path_segments(address), path_segments(template)
    return not any(is_parameter(a) and not is_parameter(b) for a, b in zip(mine[len(mine) - len(theirs):], theirs))


def match_handlers(method: str, url: str, routes: list[dict[str, Any]], *, with_symbols: bool = False) -> list[dict[str, Any]]:
    """The routes that answer one request. One certain route is given alone; otherwise up to three, marked ``possible``."""
    external = re.match(r"^[a-z][a-z0-9+.-]*://[^/]*", url, re.IGNORECASE)
    address = re.split(r"[?#]", url[external.end():] if external else url, maxsplit=1)[0] or "/"
    wanted = (method or "").upper()
    certain, others = [], []
    for route in routes:
        if wanted not in ("", "*") and route["method"] not in (wanted, "ANY", "*"):
            continue
        fits = [(route_fit(address, path), _certain(address, path)) for path in _variants(route["path"]) if path_matches(address, path)
                or (address == "/" and path == "/")]
        if fits:
            fit, sure = max(fits, key=lambda item: (item[1], item[0]))
            (certain if sure else others).append((fit, route))
    chosen = certain or others
    if not chosen:
        return []
    best = max(fit for fit, _route in chosen)
    found: list[dict[str, Any]] = []
    for fit, route in chosen:
        if fit == best and all((route["handler"], route["file"], route["line"]) != (item["handler"], item["file"], item["line"]) for item in found):
            found.append({key: route[key] for key in ("handler", "file", "line", "declared")} | {"route": f"{route['method']} {route['path']}"}
                         | ({"symbols": route["symbols"]} if with_symbols else {}))
    sure = bool(certain) and len(found) == 1 and wanted not in ("", "*") and not external
    return [item if sure else {**item, "possible": True} for item in found[:MAX_POSSIBLE]]


def defaults(store: Any, registry: Any, source_resolver: Any, cache_dir: Path | None) -> tuple[Any, Any, Any, Path]:
    if store is None:
        from api_contracts.store import default_store
        store = default_store()
    if registry is None:
        from telemetry.registry import default_registry
        registry = default_registry()
    if source_resolver is None:
        from agent_tools.source import resolve_source as source_resolver
    if cache_dir is None:
        from projects.frontend.service import _cache_dir
        cache_dir = _cache_dir()
    return store, registry, source_resolver, cache_dir


def handlers_for_project(project_id: str, *, store: Any = None, registry: Any = None, source_resolver: Any = None,
                         ui_map_loader: Any = None, cache_dir: Path | None = None) -> dict[str, Any]:
    """For each back end of ``project_id``: ``handlers``, from "METHOD address" to the code that answers it. The web
    server drops the back ends the caller cannot read."""
    store, registry, source_resolver, cache_dir = defaults(store, registry, source_resolver, cache_dir)
    if ui_map_loader is None:
        from projects.frontend.service import ui_map_for_revision as ui_map_loader
    from projects.backend_routes import RoutesUnavailable

    ui_map = ui_map_loader(project_id)
    requests = sorted({(call["method"], call["url"]) for call in ui_map.get("http_calls") or [] if call.get("url")})
    rows = []
    for other, matched_by in back_ends(project_id, store):
        row: dict[str, Any] = {"project_id": other, "matched_by": matched_by}
        try:
            routes = routes_of(other, registry=registry, source_resolver=source_resolver, cache_dir=cache_dir)
        except RoutesUnavailable as exc:
            rows.append({**row, "available": False, "reason": str(exc), "handlers": {}})
            continue
        if not routes["routes"]:
            rows.append({**row, "available": False, "reason": " ".join(routes["notes"]) or "Its routes could not be read.", "handlers": {}})
            continue
        handlers = {f"{method} {url}": found for method, url in requests if (found := match_handlers(method, url, routes["routes"]))}
        rows.append({**row, "available": True, "framework": routes["framework"], "revision_id": routes["revision_id"],
                     "commit_sha": routes["commit_sha"], "routes": len(routes["routes"]), "handlers": handlers})
    return {"project_id": project_id, "revision_id": ui_map.get("revision_id"), "requests": len(requests), "back_ends": rows}
