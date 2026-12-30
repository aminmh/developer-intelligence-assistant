"""Serve the UI map of one project revision.

Plan: @.archcore/frontend-assist/frontend-developer-assistance.plan.md (Phase 2).

A revision is immutable, so its UI map is computed once from the revision's
source archive and kept as a JSON file keyed by the archive checksum, the
application folder, and the extractor version. When a map is built, its
components, routes, requests and their edges are also written into the code
graph (one collection per revision), so impact can be read from there.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

from projects.ui_source.ui_map import EXTRACTOR_VERSION, app_for_reader, build_ui_map, detect_framework, find_apps, module_coupling, unresolved_notes
from projects.ui_source.workspace import app_view
from telemetry.snapshot import ui_graph_collection

logger = logging.getLogger(__name__)
MAX_APP_ROOT = 500


class UiMapUnavailable(LookupError):
    """There is no revision source to build the map from; the message is safe to show."""


def _cache_dir() -> Path:
    from telemetry.registry import default_registry

    path = Path(default_registry().root) / "ui_maps"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _applications(project_id: str, source: Any) -> list[dict[str, Any]]:
    """The front ends of a source: those of a stored stack decision, then those its package.json files show. A decided
    member of a workspace stands for the workspace, whose map lists its members."""
    decided: list[dict[str, Any]] = []
    try:
        from projects.stack.service import MIN_CONFIDENCE, saved_stack

        decided = [app_for_reader(source.path, _package_folder(source.path, item["root"])[0], item["requests_reader"])
                   for item in (saved_stack(project_id, source) or {}).get("applications", [])
                   if item["requests_reader"] and item.get("confidence", 1) >= MIN_CONFIDENCE]
    except Exception:  # noqa: BLE001 — a stored decision only improves the map
        logger.warning("stored stack could not be read project=%s", project_id, exc_info=True)
    decided = list({app["root"]: app for app in reversed(decided)}.values())[::-1]
    known = {app["root"] for app in decided}
    return [*decided, *(app for app in find_apps(source.path) if app["root"] not in known)]


def _package_folder(root: Path, folder: str) -> tuple[str, bool]:
    """The folder to read an application from, and whether it is a workspace above it: without a package.json of its own,
    an application's shared code and import paths are only known from there."""
    parts = folder.split("/") if folder else []
    for length in range(len(parts), -1, -1):
        base = "/".join(parts[:length])
        if (Path(root) / base / "package.json").is_file():
            return base, length < len(parts)
    return folder, False


def ui_map_for_revision(project_id: str, revision_id: str | None = None, app_root: str | None = None, *,
                        registry: Any = None, source_resolver: Any = None, cache_dir: Path | None = None,
                        graph: Any = None, report_store: Any = None, application: tuple[str, str] | None = None) -> dict[str, Any]:
    """The UI map of ``revision_id`` (default: the project's newest ready revision), with each component's line
    coverage from the commit's newest coverage upload, read on every request. ``application`` is a decided (folder,
    reader): then no application is searched for."""
    from agent_tools.types import ToolCallRejected, ToolContext

    if registry is None:
        from telemetry.registry import default_registry
        registry = default_registry()
    if source_resolver is None:
        from agent_tools.source import resolve_source as source_resolver
    # Any folder name an application was found under is fine: below it is only compared with those, never opened.
    if app_root and (len(app_root) > MAX_APP_ROOT or not app_root.isprintable() or {"", ".", ".."} & set(app_root.split("/"))):
        raise ValueError("Invalid application folder.")

    revision = (registry.get_by_revision_id(project_id, revision_id) if revision_id
                else registry.latest_ready(project_id))
    if not revision or revision.get("state") != "ready":
        from telemetry.registry import no_revision_reason
        raise UiMapUnavailable(no_revision_reason(registry, project_id))
    try:
        source = source_resolver(ToolContext(workflow="chat", project_id=project_id, revision_id=revision["revision_id"]))
    except ToolCallRejected as exc:
        raise UiMapUnavailable(exc.message) from exc

    if application is None:
        apps = _applications(project_id, source)
    else:
        base, member_of = _package_folder(source.path, application[0])
        apps, app_root = [app_for_reader(source.path, base, application[1])], application[0] if member_of else base
    app = next((item for item in apps if item["root"] == app_root), None) if app_root is not None else (apps[0] if apps else None)
    member = None
    if app_root is not None and app is None:
        # An application of a workspace: it is cut out of the map of the package.json above it.
        above = [item for item in apps if not item["root"] or app_root.startswith(item["root"] + "/")]
        app = max(above, key=lambda item: len(item["root"]), default=None)
        if app is None:
            raise ValueError("No front-end application in that folder.")
        member = app_root[len(app["root"]):].lstrip("/")
    checksum = source.archive_sha256 or revision.get("source_archive_sha256") or ""
    read_as = ""
    if app:                                             # only a decision that differs from the package.json needs its own map
        shown = detect_framework(Path(source.path) / app["root"]) or {}
        if (shown.get("framework"), shown.get("meta_framework")) != (app["framework"], app["meta_framework"]):
            read_as = f":{app['framework']}:{app['meta_framework'] or ''}"
    key = hashlib.sha256(f"{checksum}:{app['root'] if app else ''}{read_as}".encode()).hexdigest()[:32]
    cache = (cache_dir or _cache_dir()) / f"{key}-v{EXTRACTOR_VERSION}.json"
    ui_map = None
    if checksum and cache.is_file():
        try:
            ui_map = json.loads(cache.read_text())
        except (OSError, ValueError):
            ui_map = None
    if ui_map is None:
        ui_map = build_ui_map(source.path, app, apps=apps)
        if checksum:
            temporary = cache.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            temporary.write_text(json.dumps(ui_map, separators=(",", ":")))
            os.replace(temporary, cache)
    ui_map = {**ui_map, "apps": apps}                   # the stored map may come from a read that knew other applications
    # The graph holds one collection per revision, while the map cache is keyed by source: a revision whose source
    # matches a cached map still needs its own collection. A marker beside the cache records each collection written,
    # and is left unset when the write fails (graph down), so the next read retries.
    collection = ui_graph_collection(project_id, revision["revision_id"], app["root"] if app else "")
    marker = cache.parent / "graph-written" / f"{cache.stem}-{hashlib.sha256(collection.encode()).hexdigest()[:16]}"
    if not (checksum and marker.exists()) and write_ui_graph(collection, ui_map, graph=graph) and checksum:
        marker.parent.mkdir(exist_ok=True)
        marker.touch()
    if member is not None:
        ui_map = app_view(ui_map, member, coupling=module_coupling, notes=unresolved_notes)
        if ui_map is None:
            raise ValueError(f"{app_root} is not listed as an application of its workspace." if application else "No front-end application in that folder.")
    base = f"{app['root']}/" if app and app["root"] else ""
    # `apps` lists every choice of the page; `app` is the one this map is for, while files stay relative to `app_root`.
    choices = [choice for item in ui_map["apps"] for choice in (
        [item, *({**item, "root": base + part["root"], "name": part["name"], "workspace": item["root"]}
                 for part in ui_map.get("workspace_apps") or [])] if app and item["root"] == app["root"] else [item])]
    ui_map = {**ui_map, "apps": choices, "app": app_root if app_root is not None else ui_map.get("app_root") or ""}
    return {"project_id": project_id, "revision_id": revision["revision_id"],
            "revision": {key: revision.get(key) for key in ("revision_id", "commit_sha", "source_kind", "created_at")},
            **ui_map, "components": _with_coverage(ui_map.get("components") or [], project_id, revision.get("commit_sha"),
                                                   report_store)}


def _with_coverage(components: list[dict[str, Any]], project_id: str, commit_sha: str | None,
                   report_store: Any) -> list[dict[str, Any]]:
    """Components with ``coverage`` (frontend-tests-and-vitals clauses 4-5). A coverage row matches a component's file
    when either path ends with the other at a folder boundary, since CI and the app root may start at different folders."""
    try:
        if report_store is None:
            from projects.ui_source.frontend_reports import ToolReportStore
            report_store = ToolReportStore()
        rows = ((report_store.get(project_id, commit_sha).get("coverage") or {}).get("rows") if commit_sha else None)
    except Exception:  # noqa: BLE001 — the map stands on its own
        rows = None
    if not rows:
        return [{**component, "coverage": {"measured": False}} for component in components]
    by_name: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_name.setdefault(row["file"].rsplit("/", 1)[-1], []).append(row)

    def match(file: str) -> dict[str, Any] | None:
        best = None
        for row in by_name.get(file.rsplit("/", 1)[-1], []):
            path = row["file"]
            if path == file or path.endswith("/" + file) or file.endswith("/" + path):
                if best is None or len(path) < len(best["file"]):
                    best = row
        return best

    out = []
    for component in components:
        row = match(component["file"])
        if row is None:
            coverage = {"measured": False, "reason": "The coverage report does not list this file."}
        else:
            total, covered = row["lines_total"], row["lines_covered"]
            coverage = {"measured": True, "lines_total": total, "lines_covered": covered,
                        "percent": round(100 * covered / total, 1) if total else None}
        out.append({**component, "coverage": coverage})
    return out


def write_ui_graph(collection: str, ui_map: dict[str, Any], *, graph: Any = None) -> dict[str, int]:
    """Write the map's components, routes and requests, and the edges between them, into the code graph.
    Never raises: without Neo4j the map is still served, and impact reads fall back to it."""
    try:
        if graph is None:
            from inspection.graph import InspectionGraph
            graph = InspectionGraph()
        if graph._get_store() is None:
            return {}
        component_id = lambda value: f"{collection}|c|{value}"   # noqa: E731
        route_id = lambda index: f"{collection}|r|{index}"        # noqa: E731
        request_id = lambda index: f"{collection}|q|{index}"      # noqa: E731
        components = [{"id": component_id(c["id"]), "collection": collection, "component_id": c["id"], "name": c["name"],
                       "file": c["file"], "kind": c.get("kind"), "layout": bool(c.get("layout")),
                       "unused": bool(c.get("unused"))} for c in ui_map.get("components") or []]
        routes = [{"id": route_id(index), "collection": collection, "path": r["path"], "file": r.get("file"),
                   "component_id": r.get("component_id")} for index, r in enumerate(ui_map.get("routes") or [])]
        requests = [{"id": request_id(q["id"]), "collection": collection, "method": q["method"], "url": q.get("url"),
                     "file": q["file"], "line": q.get("line")} for q in ui_map.get("http_calls") or []]
        known = {c["id"] for c in ui_map.get("components") or []}
        edges: dict[str, list[dict[str, Any]]] = {"RENDERS": [], "USES": [], "REQUESTS": [], "WRAPS": []}
        for index, route in enumerate(ui_map.get("routes") or []):
            if route.get("component_id") in known:
                edges["RENDERS"].append({"source": route_id(index), "target": component_id(route["component_id"]), "properties": {}})
            for layout in route.get("layouts") or []:
                if layout in known:
                    edges["WRAPS"].append({"source": component_id(layout), "target": route_id(index), "properties": {}})
        for component in ui_map.get("components") or []:
            for child in component.get("uses") or []:
                if child in known:
                    edges["USES"].append({"source": component_id(component["id"]), "target": component_id(child), "properties": {}})
            untraced = set(component.get("via_imports_unresolved") or [])
            for call in dict.fromkeys([*(component.get("http_calls") or []), *(component.get("via_imports") or [])]):
                edges["REQUESTS"].append({"source": component_id(component["id"]), "target": request_id(call),
                                          "properties": {"traced": call not in untraced}})
        return graph.replace_ui_map(collection, {"components": components, "routes": routes, "requests": requests}, edges)
    except Exception:  # noqa: BLE001 — the graph is an index of the map, never a reason to fail serving it
        return {}


def checks_for_revision(project_id: str, revision_id: str | None = None, *, registry: Any = None,
                        source_resolver: Any = None, cache_dir: Path | None = None,
                        report_store: Any = None) -> dict[str, Any]:
    """Front-end static checks (accessibility, security, reliability, performance) for one revision, cached like the UI map."""
    from agent_tools.types import ToolCallRejected, ToolContext
    from projects.ui_source.frontend_checks import CHECKS_VERSION, run_on_directory

    if registry is None:
        from telemetry.registry import default_registry
        registry = default_registry()
    if source_resolver is None:
        from agent_tools.source import resolve_source as source_resolver
    revision = (registry.get_by_revision_id(project_id, revision_id) if revision_id
                else registry.latest_ready(project_id))
    if not revision or revision.get("state") != "ready":
        from telemetry.registry import no_revision_reason
        raise UiMapUnavailable(no_revision_reason(registry, project_id))
    try:
        source = source_resolver(ToolContext(workflow="chat", project_id=project_id, revision_id=revision["revision_id"]))
    except ToolCallRejected as exc:
        raise UiMapUnavailable(exc.message) from exc
    checksum = source.archive_sha256 or revision.get("source_archive_sha256") or ""
    cache = (cache_dir or _cache_dir()) / f"checks-{hashlib.sha256(checksum.encode()).hexdigest()[:32]}-{CHECKS_VERSION}.json"
    result = None
    if checksum and cache.is_file():
        try:
            result = json.loads(cache.read_text())
        except (OSError, ValueError):
            result = None
    if result is None:
        result = run_on_directory(source.path)
        if checksum:
            temporary = cache.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            temporary.write_text(json.dumps(result, separators=(",", ":")))
            os.replace(temporary, cache)
    return {"project_id": project_id, "revision_id": revision["revision_id"],
            **_with_uploads(result, project_id, revision.get("commit_sha"), report_store)}


def _with_uploads(result: dict[str, Any], project_id: str, commit_sha: str | None, report_store: Any) -> dict[str, Any]:
    """The cached source checks plus the findings of the tool reports CI uploaded for the revision's commit, read on
    every request so a report uploaded after the checks were cached still shows."""
    from projects.ui_source.frontend_checks import AREAS, uploaded_findings

    try:
        if report_store is None:
            from projects.ui_source.frontend_reports import ToolReportStore
            report_store = ToolReportStore()
        reports = report_store.get(project_id, commit_sha) if commit_sha else {}
    except Exception:  # noqa: BLE001 — the source checks stand on their own
        reports = {}
    findings, measured = uploaded_findings(reports)
    merged = [*result.get("findings", []), *findings]
    severity = {"ERROR": 0, "WARNING": 1, "INFO": 2}
    merged.sort(key=lambda f: (AREAS.index(f["area"]), severity[f["severity"]], f["file"], f["line"]))
    by_area = dict(result.get("by_area") or {})
    for finding in findings:
        by_area[finding["area"]] = by_area.get(finding["area"], 0) + 1
    return {**result, "findings": merged, "by_area": by_area, "tool_reports": measured}


# ── existing implementations ─────────────────────────────────────────────────

_PART = re.compile(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])")
_QUERY_STOP = {"the", "and", "for", "with", "from", "into", "that", "this", "which", "where", "should", "want", "need"}
_KIND_ORDER = {"route": 0, "component": 1, "store": 2, "request": 3, "operation": 4}
MAX_EXISTING = 20


def _word_set(*texts: Any) -> set[str]:
    """Lower-case words of names and paths, split on case and punctuation, plurals folded: `OrdersView` -> order, view."""
    words: set[str] = set()
    for value in texts:
        for part in _PART.findall(str(value or "")):
            word = part.lower()
            if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
                word = word[:-1]
            if len(word) >= 3:
                words.add(word)
    return words


def existing_implementations(project_id: str, query: str, *, revision_id: str | None = None,
                             ui_map_loader: Any = None, operations_loader: Any = None) -> dict[str, Any]:
    """Routes, components, stores, requests and API operations ranked by the words of a feature description.

    A word found in a name, route path, selector, request or operation summary scores 3; found only in a file path,
    1. Each match names the words it matched. Spec: @.archcore/frontend-assist/agent-project-reads.spec.md
    """
    words = sorted(_word_set(query) - _QUERY_STOP)
    if not words:
        raise ValueError("Describe the feature in words of 3 or more letters.")
    ui_map = (ui_map_loader or ui_map_for_revision)(project_id, revision_id)
    candidates: list[tuple[str, str, str | None, int | None, set[str], set[str]]] = []
    for route in ui_map.get("routes") or []:
        candidates.append(("route", route["path"], route.get("file"), route.get("line"),
                           _word_set(route["path"], route.get("component")), _word_set(route.get("file"))))
    for component in ui_map.get("components") or []:
        candidates.append(("component", component["name"], component["file"], component.get("line"),
                           _word_set(component["name"], component.get("selector")), _word_set(component["file"])))
    for store in ui_map.get("stores") or []:
        candidates.append(("store", store["name"], store["file"], store.get("line"), _word_set(store["name"]),
                           _word_set(store["file"])))
    for call in ui_map.get("http_calls") or []:
        label = f"{call['method']} {call.get('url') or call.get('raw')}"
        candidates.append(("request", label, call["file"], call.get("line"), _word_set(call.get("url"), call.get("symbol")),
                           _word_set(call["file"])))
    if operations_loader is None:
        operations_loader = _contract_operations
    for operation in operations_loader(project_id) or []:
        candidates.append(("operation", operation["operation"], None, None,
                           _word_set(operation["operation"], operation.get("summary")), set()))
    matches = []
    for kind, name, file, line, named, located in candidates:
        matched = [word for word in words if word in named or word in located]
        if not matched:
            continue
        score = sum(3 if word in named else 1 for word in matched)
        matches.append({"kind": kind, "name": name, "file": file, "line": line, "score": score, "matched": matched})
    matches.sort(key=lambda m: (-m["score"], _KIND_ORDER[m["kind"]], m["name"]))
    return {"project_id": project_id, "revision_id": ui_map.get("revision_id"), "query_words": words,
            "matches": [{k: v for k, v in m.items() if v is not None} for m in matches[:MAX_EXISTING]],
            "matches_total": len(matches)}


def _contract_operations(project_id: str) -> list[dict[str, Any]]:
    """Operations of the contracts the project owns or uses, from each contract's newest valid version."""
    from routers.api_contracts import contract_service

    store = contract_service.store
    source_ids = list(dict.fromkeys([row["source_id"] for row in store.list_sources(project_id=project_id)]
                                    + [row["source_id"] for row in store.list_attachments(project_id=project_id)]))
    operations = []
    for source_id in source_ids:
        version = store.newest_valid_version(source_id, with_model=True)
        if version is None:
            continue
        name = store.get_source(source_id)["name"]
        for key, operation in version["model"]["operations"].items():
            operations.append({"operation": key, "summary": operation.get("summary") or "", "contract": name})
    return operations
