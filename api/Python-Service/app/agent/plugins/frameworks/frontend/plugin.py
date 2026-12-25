"""Angular, React, and Vue framework plugins.

Plan: @.archcore/frontend-assist/frontend-developer-assistance.plan.md (Phase 2).

The three frameworks differ in how they declare routes, components, and stores,
but the result has one shape, so one extractor (``projects.ui_source.ui_map``)
does the work and each plugin only names its framework. Detection reads
``package.json``; confidence stays below the PHP framework plugins so a Laravel
or Symfony project that ships a front end is still profiled as PHP.
"""

from __future__ import annotations

from agent.core.capability import Capability
from agent.core.types import AnalysisFinding, AnalysisResult, AnalysisScope, DetectionResult, Project, RuntimeInspection, Tool, Workspace
from agent.interfaces.validator import Validator

FRONTEND_CONFIDENCE = 0.8
# The first package an app depends on directly decides where its dev server listens by default.
DEV_SERVER_PORTS = (("@angular/core", 4200), ("vite", 5173), ("next", 3000), ("nuxt", 3000), ("@vue/cli-service", 8080))


def dev_origin(app_dir) -> str:
    """The default dev server address of the app in ``app_dir``, or "" when no known package tells."""
    from agent.plugins.languages.typescript.packages import manifest_dependencies

    direct, _dev = manifest_dependencies(app_dir)
    port = next((port for package, port in DEV_SERVER_PORTS if package in direct), None)
    return f"http://localhost:{port}" if port else ""


class _FrontendFrameworkPlugin:
    name = ""
    language = "typescript"
    capabilities = (Capability.AST_ANALYSIS, Capability.DEPENDENCY_ANALYSIS, Capability.PAGE_ROUTES)

    def provide(self, capability: Capability, context) -> list:
        """``page_routes``: the UI map's routes as pages a browser test can open (redirects and catch-alls left out)."""
        if capability != Capability.PAGE_ROUTES:
            return []
        import re

        from agent.core.records import PageRecord
        from projects.ui_source.ui_map import build_ui_map

        app = self._app(context.root)
        if app is None:
            return []
        ui_map = build_ui_map(context.root, app)
        prefix = f"{app['root']}/" if app.get("root") else ""
        origin = dev_origin(context.root / app["root"])
        records = []
        for route in ui_map["routes"]:
            path = route.get("path") or ""
            if route.get("redirect") or not path.startswith("/") or "*" in path:
                continue
            template = re.sub(r":(\w+)\??", r"{\1}", path)
            records.append(PageRecord(framework=self.name, path=template, component=route.get("component"),
                                      file=prefix + (route.get("source_file") or route.get("file") or ""),
                                      line=route.get("line") or 1, params=tuple(re.findall(r"\{(\w+)\}", template)),
                                      origin=origin))
        return list({record.path: record for record in records}.values())

    def _app(self, root) -> dict | None:
        from projects.ui_source.ui_map import find_apps

        return next((app for app in find_apps(root) if app["framework"] == self.name), None)

    def detect(self, project: Project) -> DetectionResult:
        try:
            app = self._app(project.root)
        except OSError:
            app = None
        if app is None:
            return DetectionResult(name=self.name, confidence=0.0)
        version = self.installed_version(project.root, app).version
        return DetectionResult(name=self.name, confidence=FRONTEND_CONFIDENCE, version=version)

    def installed_version(self, root, app: dict | None = None):
        """Installed version of the framework's own package for its app under ``root``, lockfile first."""
        from agent.core.versions import InstalledVersion
        from agent.plugins.languages.typescript.packages import installed_framework_version

        if app is None:
            try:
                app = self._app(root)
            except OSError:
                app = None
        if app is None:
            return InstalledVersion(None, None, "unknown")
        return installed_framework_version(self, root, app["root"])

    def analyze(self, workspace: Workspace, runtime_routes: bool = False) -> AnalysisResult:
        """Static only; ``runtime_routes`` exists so offline callers can state that no runtime is used."""
        from projects.ui_source.ui_map import build_ui_map

        scope = AnalysisScope(kind="ui", detail=f"{self.name} routes, components, stores, and HTTP calls")
        app = self._app(workspace.root)
        if app is None:
            return AnalysisResult(scope=scope, summary=f"No {self.name} application found.")
        ui_map = build_ui_map(workspace.root, app)
        routes = [{"method": "PAGE", "uri": route["path"], "action": route["component"] or route["file"] or "?",
                   "name": None, "middleware": [], "file": route["source_file"]}
                  for route in ui_map["routes"] if not route["redirect"]]
        components = [{"name": component["name"], "kind": component["kind"], "file": component["file"]}
                      for component in ui_map["components"]]
        label = ui_map.get("meta_framework") or self.name
        summary = (f"{label} application: {len(routes)} routes, {len(components)} components, "
                   f"{len(ui_map['stores'])} stores, {len(ui_map['http_calls'])} HTTP calls.")
        return AnalysisResult(
            scope=scope, summary=summary,
            findings=[AnalysisFinding(message=note, kind="info") for note in ui_map["notes"]],
            data={"routes": routes, "frontend": {"views": [], "components": components, "route_view_links": []},
                  "ui_map": ui_map},
        )

    def inspect_runtime(self, runtime: object) -> RuntimeInspection:
        return RuntimeInspection(name=self.name, version=None, capabilities=self.capabilities, detail="")

    def get_tools(self) -> list[Tool]:
        return []

    def get_validators(self) -> list[Validator]:
        return []


class AngularFrameworkPlugin(_FrontendFrameworkPlugin):
    name = "angular"
    knowledge_file = "angular.knowledge.yml"


class ReactFrameworkPlugin(_FrontendFrameworkPlugin):
    name = "react"
    knowledge_file = "react.knowledge.yml"
    language = "javascript"


class VueFrameworkPlugin(_FrontendFrameworkPlugin):
    name = "vue"
    knowledge_file = "vue.knowledge.yml"
    language = "javascript"
