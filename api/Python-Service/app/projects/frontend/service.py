"""Serve the UI map of one project revision.

Plan: @.archcore/frontend-assist/frontend-developer-assistance.plan.md (Phase 2).

A revision is immutable, so its UI map is computed once from the revision's
source archive and kept as a JSON file keyed by the archive checksum, the
application folder, and the extractor version. Nothing is written to the graph
database: the map already holds the route -> component -> store -> request
edges, and later contract checks read them from here.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from projects.frontend.ui_map import EXTRACTOR_VERSION, build_ui_map, find_apps

_APP_ROOT = re.compile(r"^[A-Za-z0-9_.@-]+(/[A-Za-z0-9_.@-]+){0,3}$")


class UiMapUnavailable(LookupError):
    """There is no revision source to build the map from; the message is safe to show."""


def _cache_dir() -> Path:
    from telemetry.registry import default_registry

    path = Path(default_registry().root) / "ui_maps"
    path.mkdir(parents=True, exist_ok=True)
    return path


def ui_map_for_revision(project_id: str, revision_id: str | None = None, app_root: str | None = None, *,
                        registry: Any = None, source_resolver: Any = None, cache_dir: Path | None = None) -> dict[str, Any]:
    """The UI map of ``revision_id`` (default: the project's newest ready revision)."""
    from agent_tools.types import ToolCallRejected, ToolContext

    if registry is None:
        from telemetry.registry import default_registry
        registry = default_registry()
    if source_resolver is None:
        from agent_tools.source import resolve_source as source_resolver
    if app_root is not None and (not _APP_ROOT.match(app_root) or ".." in app_root.split("/")):
        raise ValueError("Invalid application folder.")

    revision = (registry.get_by_revision_id(project_id, revision_id) if revision_id
                else registry.latest_ready(project_id))
    if not revision or revision.get("state") != "ready":
        raise UiMapUnavailable("The project has no indexed revision yet. Index the project first.")
    try:
        source = source_resolver(ToolContext(workflow="chat", project_id=project_id, revision_id=revision["revision_id"]))
    except ToolCallRejected as exc:
        raise UiMapUnavailable(exc.message) from exc

    apps = find_apps(source.path)
    app = next((item for item in apps if item["root"] == app_root), None) if app_root is not None else (apps[0] if apps else None)
    if app_root is not None and app is None:
        raise ValueError("No front-end application in that folder.")
    checksum = source.archive_sha256 or revision.get("source_archive_sha256") or ""
    key = hashlib.sha256(f"{checksum}:{app['root'] if app else ''}".encode()).hexdigest()[:32]
    cache = (cache_dir or _cache_dir()) / f"{key}-v{EXTRACTOR_VERSION}.json"
    ui_map = None
    if checksum and cache.is_file():
        try:
            ui_map = json.loads(cache.read_text())
        except (OSError, ValueError):
            ui_map = None
    if ui_map is None:
        ui_map = build_ui_map(source.path, app)
        if checksum:
            temporary = cache.with_suffix(f".{os.getpid()}.tmp")
            temporary.write_text(json.dumps(ui_map, separators=(",", ":")))
            os.replace(temporary, cache)
    return {"project_id": project_id, "revision_id": revision["revision_id"],
            "revision": {key: revision.get(key) for key in ("revision_id", "commit_sha", "source_kind", "created_at")},
            **ui_map}


def checks_for_revision(project_id: str, revision_id: str | None = None, *, registry: Any = None,
                        source_resolver: Any = None, cache_dir: Path | None = None) -> dict[str, Any]:
    """Front-end static checks (accessibility, security, reliability, performance) for one revision, cached like the UI map."""
    from agent_tools.types import ToolCallRejected, ToolContext
    from code_quality.frontend_checks import CHECKS_VERSION, run_on_directory

    if registry is None:
        from telemetry.registry import default_registry
        registry = default_registry()
    if source_resolver is None:
        from agent_tools.source import resolve_source as source_resolver
    revision = (registry.get_by_revision_id(project_id, revision_id) if revision_id
                else registry.latest_ready(project_id))
    if not revision or revision.get("state") != "ready":
        raise UiMapUnavailable("The project has no indexed revision yet. Index the project first.")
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
            temporary = cache.with_suffix(f".{os.getpid()}.tmp")
            temporary.write_text(json.dumps(result, separators=(",", ":")))
            os.replace(temporary, cache)
    return {"project_id": project_id, "revision_id": revision["revision_id"], **result}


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
