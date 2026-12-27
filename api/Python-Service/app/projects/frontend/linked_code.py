"""The routes and requests of linked projects, read as their detected stack says.

Only the stack layer decides which application is read and how: when it cannot, the answer is the reason, never a guess
by package name. Spec: @.archcore/linked-repositories/linked-repositories.spec.md
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from projects.stack.model import StackUnavailable

FOUND_BY_AI = "ai"
FOUND_BY_PARSER = "parser"


class LinkedCodeUnavailable(LookupError):
    """One side of a link could not be read; the message is safe to show."""


@dataclass
class LinkedCode:
    """Reads one side of a link at one revision. The parts can be replaced in tests."""

    registry: Any = None
    source_resolver: Any = None
    cache_dir: Path | None = None
    stack_store: Any = None
    model_call: Callable[..., Any] | None = None
    _routes: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.registry is None:
            from telemetry.registry import default_registry
            self.registry = default_registry()
        if self.source_resolver is None:
            from agent_tools.source import resolve_source
            self.source_resolver = resolve_source
        if self.cache_dir is None:
            from projects.frontend.service import _cache_dir
            self.cache_dir = _cache_dir()
        if self.stack_store is None:
            from projects.stack.store import default_store
            self.stack_store = default_store()

    def revision(self, project_id: str, revision_id: str | None = None) -> dict[str, Any]:
        from projects.linked_versions import newest_revision

        found = self.registry.get_by_revision_id(project_id, revision_id) if revision_id else newest_revision(project_id, self.registry)
        if not found or found.get("state") != "ready":
            raise LinkedCodeUnavailable("It has no indexed revision yet." if not revision_id else "The revision is not indexed.")
        return found

    def source(self, project_id: str, revision: dict[str, Any]) -> Any:
        from agent_tools.types import ToolCallRejected, ToolContext

        try:
            return self.source_resolver(ToolContext(workflow="chat", project_id=project_id, revision_id=revision["revision_id"]))
        except ToolCallRejected as exc:
            raise LinkedCodeUnavailable(exc.message) from exc

    def _side(self, project_id: str, revision_id: str | None, part: str) -> tuple[dict[str, Any], Any, list[dict[str, Any]]]:
        """The revision, its source and its applications of one part ("frontend" or "backend")."""
        from projects.stack.service import application_for, stack_of

        revision = self.revision(project_id, revision_id)
        source = self.source(project_id, revision)
        try:
            applications = application_for(stack_of(project_id, source, store=self.stack_store, model_call=self.model_call), part)
        except StackUnavailable as exc:
            raise LinkedCodeUnavailable(str(exc)) from exc
        if not applications:
            raise LinkedCodeUnavailable(f"No {'front end' if part == 'frontend' else 'back end'} was found in this repository. "
                                        "An operator can correct its stack under Linked repositories.")
        return revision, source, applications

    def _found_by_ai(self, project_id: str, source: Any, application: dict[str, Any], kind: str) -> dict[str, Any]:
        from projects.stack.extract import extract

        try:
            return extract(project_id, source, application, kind, store=self.stack_store, model_call=self.model_call)
        except StackUnavailable as exc:
            raise LinkedCodeUnavailable(str(exc)) from exc

    def routes(self, project_id: str, revision_id: str | None = None) -> dict[str, Any]:
        """``routes`` of the project's back ends, each with ``handler``, ``file``, ``line`` and ``found_by``. It never
        returns an empty list: a back end without readable routes is unavailable, with the reason."""
        from projects.frontend.handlers import routes_of
        from projects.stack.extract import ROUTES

        revision, source, applications = self._side(project_id, revision_id, "backend")
        key = (project_id, revision["revision_id"])
        if key in self._routes:
            return self._routes[key]
        routes, notes = [], []
        for application in applications:
            if application["routes_reader"]:
                found = routes_of(project_id, registry=self.registry, source_resolver=self.source_resolver, cache_dir=self.cache_dir,
                                  revision_id=revision["revision_id"], application=(application["root"], application["routes_reader"]))
                routes += [{**route, "found_by": FOUND_BY_PARSER} for route in found["routes"]]
            else:
                found = self._found_by_ai(project_id, source, application, ROUTES)
                routes += [{"method": "ANY" if item["method"] == "*" else item["method"], "path": item["path"], "handler": item["name"] or "route",
                            "file": item["file"], "line": item["line"], "symbols": [], "span": None,
                            "declared": f"{item['file']}:{item['line']}", "found_by": FOUND_BY_AI} for item in found["items"]]
            notes += found["notes"]
        if not routes:
            raise LinkedCodeUnavailable(" ".join(notes) or "Its routes could not be read.")
        routes = list({(route["method"], route["path"], route["file"]): route for route in routes}.values())   # two may share one manifest
        self._routes[key] = {"routes": routes, "notes": notes, "revision_id": revision["revision_id"], "commit_sha": revision.get("commit_sha"),
                             "framework": _named(applications)}
        return self._routes[key]

    def ui_maps(self, project_id: str, revision_id: str | None = None) -> dict[str, Any]:
        """``maps``: one UI map per front end. Files are relative to the repository. A map whose requests the model found
        has no components or screens (``found_by`` is "ai")."""
        from projects.frontend.service import UiMapUnavailable, ui_map_for_revision
        from projects.stack.extract import REQUESTS

        revision, source, applications = self._side(project_id, revision_id, "frontend")
        maps = []
        for application in applications:
            if application["requests_reader"]:
                try:
                    found = ui_map_for_revision(project_id, revision["revision_id"], registry=self.registry, source_resolver=self.source_resolver,
                                                cache_dir=self.cache_dir, application=(application["root"], application["requests_reader"]))
                except (UiMapUnavailable, ValueError) as exc:
                    raise LinkedCodeUnavailable(str(exc)) from exc
                maps.append({**from_repository_root(found), "found_by": FOUND_BY_PARSER})
            else:
                found = self._found_by_ai(project_id, source, application, REQUESTS)
                calls = [{"id": number, "method": item["method"], "url": item["path"], "file": item["file"], "line": item["line"],
                          "symbol": item["name"]} for number, item in enumerate(found["items"])]
                maps.append({"app": application["root"], "components": [], "routes": [], "http_calls": calls, "notes": found["notes"],
                             "incomplete": found["incomplete"], "found_by": FOUND_BY_AI})
        return {"maps": maps, "revision_id": revision["revision_id"], "commit_sha": revision.get("commit_sha"), "framework": _named(applications)}


def _named(applications: list[dict[str, Any]]) -> str | None:
    return ", ".join(dict.fromkeys(item["framework"] for item in applications if item["framework"])) or None


def from_repository_root(ui_map: dict[str, Any]) -> dict[str, Any]:
    root = ui_map.get("app_root")                       # the workspace's folder when the application is part of one
    if not root:
        return ui_map
    return {**ui_map, **{part: [{**item, "file": f"{root}/{item['file']}"} if item.get("file") else item for item in ui_map.get(part) or []]
                         for part in ("components", "http_calls", "unreached_calls", "routes")}}
