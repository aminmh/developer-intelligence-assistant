"""The back-end code that answers a front-end project's requests.

Each request address of the UI map is matched with the routes of the back end the project talks to, and each route
with the controller method (or function) that handles it. Spec: @.archcore/frontend-assist/request-handlers.spec.md
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

from projects.api_paths import is_parameter, partners, path_matches, path_segments, route_fit

logger = logging.getLogger(__name__)
ROUTES_VERSION = 4                                     # raise when the stored route shape or the handler lookup changes
MAX_POSSIBLE = 3
MAX_SOURCE_LINES = 200
MAX_PREFIX = 2                                         # segments of an assumed prefix: `/api/v1`
_HOST = re.compile(r"^[a-z][a-z0-9+.-]*://[^/]*", re.IGNORECASE)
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

def _method_of(facts: Any, owner: str, name: str) -> tuple[str, int, str, list[int] | None] | None:
    """(file, line, class, first and last line) of a method: in the class, its traits, then its parents and theirs."""
    seen: set[str] = set()

    def in_class(fqn: str) -> tuple[str, int, str, list[int] | None] | None:
        if fqn in seen:
            return None
        seen.add(fqn)
        cls, file = facts.class_(fqn), facts.file_of(fqn)
        if cls is None or file is None:
            return None
        for method in cls.get("methods") or []:
            if str(method.get("name", "")).lower() == name.lower():      # PHP method names ignore case
                return file["path"], method.get("name_line") or method.get("line"), fqn, _span(method)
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


def _span(item: dict[str, Any] | None) -> list[int] | None:
    """The first and last line of a method or function, attributes included."""
    return [int(item["line"]), int(item["end_line"])] if item and item.get("line") and item.get("end_line") else None


def _handler(route: dict[str, Any], facts: Any) -> dict[str, Any]:
    """How the page names a route's handler, and where it is: ``file`` is None when it is not in the project. ``symbols`` are
    the names telemetry can know it by: of the route's class, and of the class or trait that has the method. ``span`` holds
    the first and last line of its code, when they are known."""
    action = str(route.get("action") or "")
    if action.startswith("function:"):
        name = action.removeprefix("function:")
        entry = facts.file(str(route.get("file") or "")) if facts is not None else None
        code = next((item for item in (entry or {}).get("functions") or [] if item.get("name") == name), None)
        return {"handler": name, "file": route.get("file"), "line": route.get("line"), "symbols": [name], "span": _span(code)}
    if not action or action == "closure":
        return {"handler": "closure", "file": route.get("file"), "line": route.get("line"), "symbols": [], "span": None}
    owner, separator, name = action.partition("@") if "@" in action else action.partition("::")
    owner, name = owner.lstrip("\\"), name or "__invoke"
    label = owner.rsplit("\\", 1)[-1] + (f"{separator}{name}" if separator else "")
    if facts is None:
        return {"handler": label, "file": None, "line": None, "symbols": [f"{owner}::{name}"], "span": None}
    if facts.class_(owner) is None and "\\" not in owner:       # Symfony names the class of an attribute by its short name
        entry = facts.file(str(route.get("file") or ""))
        owner = next((cls["fqn"] for cls in (entry or {}).get("classes") or [] if cls.get("name") == owner), owner)
    place = _method_of(facts, owner, name)
    symbols = list(dict.fromkeys([f"{owner}::{name}", *([f"{place[2]}::{name}"] if place else [])]))
    span = place[3] if place else None
    if place is None:                                            # a package's method: the class itself, when it is here
        cls, file = facts.class_(owner), facts.file_of(owner)
        place = (file["path"], cls.get("line")) if cls and file else (None, None)
    return {"handler": label, "file": place[0], "line": place[1], "symbols": symbols, "span": span}


def handled_routes(root: str | Path, application: tuple[str, str] | None = None) -> dict[str, Any]:
    """Routes of the back end under ``root``, each with its handler; files are relative to ``root``. ``application`` is a
    decided (folder, reader)."""
    from projects.backend_routes import backend_routes

    found: dict[str, Any] = {}
    result = backend_routes(root, on_facts=lambda facts: found.update(facts=facts), application=application)
    base = os.path.relpath(result.get("root") or root, root)
    prefix = "" if base in (".", "") or base.startswith("..") else f"{Path(base).as_posix()}/"
    routes = []
    for route in result["routes"]:
        handler = _handler(route, found.get("facts"))
        declared = f"{prefix}{route['file']}" + (f":{route['line']}" if route.get("line") else "") if route.get("file") else None
        routes.append({"method": route["method"], "path": route["path"], **handler,
                       "file": f"{prefix}{handler['file']}" if handler["file"] else None, "declared": declared,
                       **({"load": "assumed"} if route.get("load") == "assumed" else {})})
    return {"framework": result["framework"], "routes": routes, "notes": result["notes"]}


def _saved_application(project_id: str, source: Any) -> tuple[str, str] | None:
    """The back end of a stored stack decision, when there is exactly one and a reader for it."""
    try:
        from projects.stack.service import MIN_CONFIDENCE, saved_stack

        found = [(item["root"], item["routes_reader"]) for item in (saved_stack(project_id, source) or {}).get("applications", [])
                 if item["routes_reader"] and item.get("confidence", 1) >= MIN_CONFIDENCE]
    except Exception:  # noqa: BLE001 — a stored decision only improves the answer
        logger.warning("stored stack could not be read project=%s", project_id, exc_info=True)
        return None
    return found[0] if len(found) == 1 else None


def routes_of(project_id: str, *, registry: Any, source_resolver: Any, cache_dir: Path, revision_id: str | None = None,
              application: tuple[str, str] | None = None) -> dict[str, Any]:
    """:func:`handled_routes` of one revision (default: the newest ready one), kept per source: reading PHP facts is slow.
    ``application`` is a decided (folder, reader); without it a stored decision is used, else the back end is searched for."""
    from agent_tools.types import ToolCallRejected, ToolContext
    from projects.backend_routes import RoutesUnavailable

    revision = registry.get_by_revision_id(project_id, revision_id) if revision_id else registry.latest_ready(project_id)
    if not revision or revision.get("state") != "ready":
        raise RoutesUnavailable("It has no indexed revision yet.")
    try:
        source = source_resolver(ToolContext(workflow="chat", project_id=project_id, revision_id=revision["revision_id"]))
    except ToolCallRejected as exc:
        raise RoutesUnavailable(exc.message) from exc
    checksum = source.archive_sha256 or revision.get("source_archive_sha256") or ""
    application = application or _saved_application(project_id, source)
    key = hashlib.sha256(":".join([checksum, *(application or ())]).encode()).hexdigest()[:32]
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
            stored = handled_routes(source.path, application) if application else handled_routes(source.path)
            if checksum and stored["routes"]:                     # an empty answer may be a parser that was not available
                temporary = cache.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
                temporary.write_text(json.dumps(stored, separators=(",", ":")))
                os.replace(temporary, cache)
    return {**stored, "revision_id": revision["revision_id"], "commit_sha": revision.get("commit_sha"),
            "root": str(source.path)}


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


def request_method(call: dict[str, Any]) -> str:
    """The method of a request in a UI map; "ANY" when the code decides it at run time."""
    return "ANY" if call.get("method_unknown") or call["method"] == "*" else call["method"]


def _address(url: str) -> tuple[str, bool]:
    """The path of a request, and whether the request names a host."""
    external = _HOST.match(url)
    return re.split(r"[?#]", url[external.end():] if external else url, maxsplit=1)[0] or "/", bool(external)


def _allows(route: dict[str, Any], method: str) -> bool:
    return not method or method in ("*", "ANY") or route["method"] in (method.upper(), "ANY", "*")


def assumed_prefix(requests: Iterable[tuple[str, str]], routes: list[dict[str, Any]]) -> str | None:
    """The first segments of the routes (`/api`) that a front end adds where its code does not show it, such as in a server
    template: the ones that give the most of its unmatched requests a route, if that is at least half of them. ``None`` when
    two prefixes do so equally well."""
    unmatched = [(method, _address(url)[0]) for method, url in requests
                 if not _address(url)[1] and path_segments(_address(url)[0]) and not match_handlers(method, url, routes, limit=1)]
    votes: Counter[tuple[str, ...]] = Counter()
    for method, address in unmatched:
        mine, prefixes = path_segments(address), set()
        for route in routes:
            for theirs in (path_segments(path) for path in _variants(route["path"]) if _allows(route, method)):
                extra = len(theirs) - len(mine)
                if not 0 < extra <= MAX_PREFIX or any(is_parameter(part) for part in theirs[:extra]):
                    continue
                pairs = list(zip(mine, theirs[extra:]))
                # Some fixed text must be shared, as in path_matches: a parameter alone fits everything.
                if all(a == b or is_parameter(a) or is_parameter(b) for a, b in pairs) and any(a == b and not is_parameter(a) for a, b in pairs):
                    prefixes.add(tuple(theirs[:extra]))
        votes.update(prefixes)
    ranked = votes.most_common(2)
    if not ranked or ranked[0][1] * 2 < len(unmatched) or (len(ranked) > 1 and ranked[1][1] == ranked[0][1]):
        return None
    return "/" + "/".join(ranked[0][0])


def ui_map_requests(ui_maps: Iterable[dict[str, Any]]) -> set[tuple[str, str]]:
    """(method, address) of every request of a front end whose address is known."""
    return {(request_method(call), call["url"]) for ui_map in ui_maps
            for call in [*(ui_map.get("http_calls") or []), *(ui_map.get("unreached_calls") or [])] if call.get("url")}


def match_handlers(method: str, url: str, routes: list[dict[str, Any]], *, with_symbols: bool = False, with_span: bool = False,
                   limit: int | None = MAX_POSSIBLE, prefix: str | None = None) -> list[dict[str, Any]]:
    """The routes that answer one request. One certain route is given alone; otherwise up to ``limit``, marked ``possible``.
    A method of "", "*" or "ANY" is not known, so routes of every method fit. A route of an assumed file is only ``possible``,
    with ``reason`` ``assumed_route_file``, and gives way to a traced one that fits as well. ``prefix`` (:func:`assumed_prefix`)
    is tried when no route fits; what it finds is ``possible`` too, with ``reason`` ``assumed_prefix``."""
    address, external = _address(url)
    wanted = (method or "").upper()
    wanted = "" if wanted in ("*", "ANY") else wanted
    certain, others = [], []
    for route in routes:
        if wanted and route["method"] not in (wanted, "ANY", "*"):
            continue
        fits = [(route_fit(address, path), _certain(address, path)) for path in _variants(route["path"]) if path_matches(address, path)
                or (address == "/" and path == "/")]
        if fits:
            fit, sure = max(fits, key=lambda item: (item[1], item[0]))
            (certain if sure else others).append((fit, route))
    chosen = certain or others
    if not chosen:
        if not prefix or external:
            return []
        start = path_segments(prefix)
        found = match_handlers(method, f"{prefix}/{address.lstrip('/')}", [route for route in routes if path_segments(route["path"])[:len(start)] == start],
                               with_symbols=with_symbols, with_span=with_span, limit=limit)
        return [{**item, "possible": True, "reason": "assumed_prefix"} for item in found]
    best = max(fit for fit, _route in chosen)
    assumed = all(route.get("load") == "assumed" for fit, route in chosen if fit == best)
    found: list[dict[str, Any]] = []
    for fit, route in chosen:
        if route.get("load") == "assumed" and not assumed:
            continue
        if fit == best and all((route["handler"], route["file"], route["line"]) != (item["handler"], item["file"], item["line"]) for item in found):
            found.append({key: route[key] for key in ("handler", "file", "line", "declared")} | {"route": f"{route['method']} {route['path']}"}
                         | ({"symbols": route["symbols"]} if with_symbols else {})
                         | ({"span": route.get("span")} if with_span else {})
                         | ({"reason": "assumed_route_file"} if assumed else {}))
    sure = bool(certain) and len(found) == 1 and bool(wanted) and not external and not assumed
    return [item if sure else {**item, "possible": True} for item in found[:limit]]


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
        prefix = assumed_prefix(requests, routes["routes"])
        handlers = {f"{method} {url}": found for method, url in requests if (found := match_handlers(method, url, routes["routes"], prefix=prefix))}
        rows.append({**row, "available": True, "framework": routes["framework"], "revision_id": routes["revision_id"],
                     "commit_sha": routes["commit_sha"], "routes": len(routes["routes"]), "handlers": handlers})
    return {"project_id": project_id, "revision_id": ui_map.get("revision_id"), "requests": len(requests), "back_ends": rows}


# ── one address (@.archcore/api-alerts-and-requests/cross-team-requests.spec.md, clauses 6-11) ──

def _contract_bases(project_id: str, store: Any) -> list[str]:
    """The base paths of the contracts a project uses: `/orders` in a contract may be `/api/v1/orders` in the back end."""
    bases: list[str] = []
    for source_id in sorted({row["source_id"] for row in store.list_attachments(project_id=project_id)}):
        model = (store.newest_valid_version(source_id, with_model=True) or {}).get("model") or {}
        bases += [base for base in ("/" + str(item).strip("/") for item in model.get("base_paths") or []) if base != "/"]
    return list(dict.fromkeys(bases))


def handler_source(root: str | Path, file: str | None, span: list[int] | None) -> dict[str, Any]:
    """The handler's own lines, without secrets: ``source``, or the ``source_missing`` reason."""
    from guardrails.secrets import GuardrailError, redact_or_block

    if not file or not span:
        return {"source_missing": "Only the place of this handler is known, not where its code ends (a closure, or a method that is not in the project)."}
    base = Path(root).resolve()
    path = (base / file).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        return {"source_missing": "The file is not in the indexed commit."}
    first, last = span
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[first - 1:last]
    try:
        clean = redact_or_block("\n".join(lines))              # before the cut: a key may cross it
    except GuardrailError:
        return {"source_missing": "The code could not be checked for secrets, so it is not shown."}
    kept = clean.text.split("\n")
    return {"source": "\n".join(kept[:MAX_SOURCE_LINES]), "source_from_line": first,
            **({"source_truncated": True} if len(kept) > MAX_SOURCE_LINES else {}),
            **({"source_redacted": sum(clean.counts.values())} if clean.redacted else {})}


def _prefix_of(project_id: str, routes: list[dict[str, Any]], ui_map_loader: Any, **sources: Any) -> str | None:
    """:func:`assumed_prefix` of a front end whose requests are not read yet; ``None`` when they cannot be read."""
    from projects.frontend.service import UiMapUnavailable, ui_map_for_revision

    try:
        ui_map = ui_map_loader(project_id) if ui_map_loader else ui_map_for_revision(project_id, **sources)
    except UiMapUnavailable:
        return None
    return assumed_prefix(ui_map_requests([ui_map]), routes)


def handlers_of_address(project_id: str, method: str, path: str, *, with_source: bool = False, store: Any = None,
                        registry: Any = None, source_resolver: Any = None, ui_map_loader: Any = None, cache_dir: Path | None = None) -> dict[str, Any]:
    """The code that answers ``method path`` in each back end of ``project_id``, also when the front end does not call it.
    ``path`` is a template or an address, with or without a contract's base path. The web server drops the back ends the
    caller cannot read, and asks for source only for a personal token."""
    from projects.backend_routes import RoutesUnavailable

    store, registry, source_resolver, cache_dir = defaults(store, registry, source_resolver, cache_dir)
    addresses = [path, *(f"{base}{path}" for base in _contract_bases(project_id, store)
                         if path.startswith("/") and path != base and not path.startswith(f"{base}/"))]
    rows = []
    for other, matched_by in back_ends(project_id, store):
        row: dict[str, Any] = {"project_id": other, "matched_by": matched_by}
        try:
            routes = routes_of(other, registry=registry, source_resolver=source_resolver, cache_dir=cache_dir)
        except RoutesUnavailable as exc:
            rows.append({**row, "available": False, "reason": str(exc), "handlers": []})
            continue
        if not routes["routes"]:
            rows.append({**row, "available": False, "reason": " ".join(routes["notes"]) or "Its routes could not be read.", "handlers": []})
            continue
        answers = [found for address in addresses if (found := match_handlers(method, address, routes["routes"], with_span=True))]
        if not answers and path_segments(_address(path)[0]):
            prefix = _prefix_of(project_id, routes["routes"], ui_map_loader, registry=registry, source_resolver=source_resolver, cache_dir=cache_dir)
            answers = [found] if prefix and (found := match_handlers(method, path, routes["routes"], with_span=True, prefix=prefix)) else []
        chosen = next((found for found in answers if not found[0].get("possible")), answers[0] if answers else [])
        handlers = []
        for found in chosen:
            span = found.pop("span")
            handlers.append({**found, **(handler_source(routes["root"], found["file"], span) if with_source else {})})
        rows.append({**row, "available": True, "framework": routes["framework"], "revision_id": routes["revision_id"],
                     "commit_sha": routes["commit_sha"], "handlers": handlers})
    return {"project_id": project_id, "method": method, "path": path, "back_ends": rows}
