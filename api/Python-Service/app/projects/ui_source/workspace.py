"""The applications of a workspace that one package.json serves (Nx, Angular CLI).

Such a workspace is read as one UI map, because its applications share libraries. This module finds the
applications, follows imports from each one's entry file to the files it contains, as its bundler does, and cuts
one application's map out of the whole. Spec: @.archcore/frontend-assist/workspace-applications.spec.md
"""

from __future__ import annotations

import posixpath
from pathlib import Path
from typing import Any, Callable, Iterable

MAX_APPS = 50
_ENTRY_NAMES = tuple(f"{name}{suffix}" for name in ("main", "index") for suffix in (".ts", ".tsx", ".js", ".jsx", ".mts", ".mjs"))
_WORKSPACE_FILES = ("angular.json", "workspace.json")


def _clean(path: Any) -> str:
    normal = posixpath.normpath(str(path or "")).lstrip("/")
    return "" if normal == "." or normal.startswith("..") else normal


def _declared(app_root: Path, files: set[str], read_json: Callable[[Path], dict[str, Any]]) -> list[tuple[str, str, dict[str, Any]]]:
    """(name, folder, configuration) of every project the workspace declares."""
    found: list[tuple[str, str, dict[str, Any]]] = []
    for config in _WORKSPACE_FILES:
        projects = read_json(app_root / config).get("projects")
        for name, value in (projects.items() if isinstance(projects, dict) else ()):
            folder = _clean(value if isinstance(value, str) else value.get("root") if isinstance(value, dict) else "")
            data = value if isinstance(value, dict) else read_json(app_root / folder / "project.json")
            found.append((str(name), folder, data))
    # Nx keeps a project.json in each project's folder; only folders that hold source files are looked at.
    folders = {"/".join(parts[:depth]) for parts in (path.split("/") for path in files) for depth in (1, 2, 3) if len(parts) > depth}
    for folder in sorted(folders):
        data = read_json(app_root / folder / "project.json")
        if data:
            found.append((str(data.get("name") or folder.rsplit("/", 1)[-1]), folder, data))
    if not found:                                            # no declaration: the folders under apps/ with an entry file
        found = [(folder.split("/")[1], folder, {}) for folder in sorted(folders) if folder.count("/") == 1 and folder.startswith("apps/")]
    return found


def workspace_apps(app_root: Path, files: set[str], read_json: Callable[[Path], dict[str, Any]]) -> list[dict[str, str]]:
    """``{"root", "name", "entry"}`` of each application of the workspace that has an entry file; empty when there are
    fewer than two, since the whole map is then that application's."""
    apps: dict[str, dict[str, str]] = {}
    for name, folder, data in _declared(app_root, files, read_json):
        # The Angular CLI's first application sits at the workspace root: its source folder stands for it.
        folder = folder or _clean(data.get("sourceRoot"))
        if not folder or folder in apps or data.get("projectType") not in (None, "application"):
            continue
        targets = data.get("targets") or data.get("architect") or {}
        build = targets.get("build") if isinstance(targets, dict) else None
        options = (build.get("options") if isinstance(build, dict) else None) or {}
        source = _clean(data.get("sourceRoot")) or f"{folder}/src"
        named = [_clean(options.get(key)) for key in ("browser", "main") if isinstance(options.get(key), str)]
        entry = next((path for path in [*named, *(f"{source}/{item}" for item in _ENTRY_NAMES)] if path in files), None)
        if entry:
            apps[folder] = {"root": folder, "name": name, "entry": entry}
    found = [apps[root] for root in sorted(apps)][:MAX_APPS]
    return found if len(found) > 1 else []


def files_from(entry: str, imports: dict[str, list[str]]) -> set[str]:
    """The files an entry file brings in, through static and lazy imports and barrels."""
    reached, pending = {entry}, [entry]
    while pending:
        for target in imports.get(pending.pop(), ()):
            if target not in reached:
                reached.add(target)
                pending.append(target)
    return reached


class Membership:
    """Which applications of a workspace hold a file. Without a workspace, everything shares one application."""

    def __init__(self, apps: list[dict[str, str]], imports: dict[str, list[str]], component_files: Iterable[str]) -> None:
        with_components = set(component_files)
        reached = {app["root"]: files_from(app["entry"], imports) for app in apps}
        self.apps = [app for app in apps if reached[app["root"]] & with_components]   # a server in the workspace has none
        if len(self.apps) < 2:
            self.apps = []
        self.files = {app["root"]: reached[app["root"]] for app in self.apps}

    def of(self, file: str | None) -> list[str]:
        return [root for root, files in self.files.items() if file in files]

    def share(self, one: Iterable[str], other: Iterable[str]) -> bool:
        return not self.apps or bool(set(one) & set(other))


def nearest(candidates: list[dict[str, Any]], user: dict[str, Any], membership: Membership) -> dict[str, Any]:
    """Of several components with one selector, the one ``user`` renders: in an application both are part of, then the
    one closest to it in the folder tree."""
    if len(candidates) == 1:
        return candidates[0]
    own = membership.of(user["file"])
    shared = [item for item in candidates if membership.share(own, membership.of(item["file"]))] or candidates
    folder = posixpath.dirname(user["file"]).split("/")

    def common(item: dict[str, Any]) -> int:
        count = 0
        for left, right in zip(folder, posixpath.dirname(item["file"]).split("/")):
            if left != right:
                break
            count += 1
        return count

    best = max(common(item) for item in shared)
    return [item for item in shared if common(item) == best][-1]


def _unreached(count: int) -> list[str]:
    return [f"{count} request(s) in its code are reached by none of its components or routes; they are listed under all applications."] if count else []


def app_view(ui_map: dict[str, Any], root: str, *, coupling: Callable[..., dict[str, Any]], notes: Callable[..., list[str]]) -> dict[str, Any] | None:
    """The part of a workspace's UI map that one application contains, or None when it has no such application.

    Files and component ids stay relative to the workspace. ``http_calls`` is read by position, so the requests are
    numbered again and every reference to them follows."""
    app = next((item for item in ui_map.get("workspace_apps") or [] if item["root"] == root), None)
    if app is None:
        return None
    files = files_from(app["entry"], ui_map.get("imports") or {})
    components = [component for component in ui_map["components"] if component["file"] in files]
    # Applications usually share one API client, so a request counts by who can make it, not by the file it is in.
    reached = {item for part in [*components, *(route for route in ui_map["routes"] if root in route["apps"])]
               for key in ("http_calls", "via_imports") for item in part.get(key) or []}
    calls = [call for call in ui_map["http_calls"] if call["id"] in reached]
    number = {call["id"]: index for index, call in enumerate(calls)}
    keep = lambda ids: [number[item] for item in ids if item in number]                 # noqa: E731
    known = {component["id"] for component in components}
    routes = []
    for route in ui_map["routes"]:
        if root not in route["apps"]:
            continue
        cut = {**route, "layouts": [item for item in route.get("layouts") or [] if item in known]}
        for key in ("http_calls", "http_calls_unresolved"):
            if key in route:
                cut[key] = keep(route[key])
        routes.append(cut)
    stores = [store for store in ui_map["stores"] if store["file"] in files]
    store_ids = {store["id"] for store in stores}
    cut_components = []
    for component in components:
        cut = {**component, "uses": [item for item in component["uses"] if item in known],
               "stores": [item for item in component["stores"] if item in store_ids],
               "layout_of": list(dict.fromkeys(route["path"] for route in routes if component["id"] in route["layouts"]))}
        for key in ("http_calls", "via_imports", "via_imports_unresolved", "field_reads_incomplete"):
            if key in component:
                cut[key] = keep(component[key])
        if "field_reads" in component:
            cut["field_reads"] = [{**read, "call": number[read["call"]]} for read in component["field_reads"] if read["call"] in number]
        cut_components.append(cut)
    imports = {path: targets for path, targets in (ui_map.get("imports") or {}).items() if path in files}
    http_calls = [{**call, "id": index} for index, call in enumerate(calls)]
    unreached = [call for call in ui_map["http_calls"] if call["file"] in files and call["id"] not in reached]
    return {**ui_map, "app": root, "routes": routes, "components": cut_components, "stores": stores, "http_calls": http_calls,
            "models": [model for model in ui_map.get("models") or [] if model.get("file") in files],
            "imports": imports, "files_scanned": len(files), "coupling": coupling(imports, sorted(files)),
            "env_vars": [{**item, "files": own} for item in ui_map.get("env_vars") or [] if (own := [f for f in item["files"] if f in files])],
            "unreached_calls": unreached, "notes": [*notes(http_calls, routes), *ui_map.get("incomplete", []), *_unreached(len(unreached))]}
