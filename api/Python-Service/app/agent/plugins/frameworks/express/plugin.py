"""Express framework plugin: routes, run hints, probe hints and node:test characterization tests.

Plan: @.archcore/test-bootstrapper/implement-legacy-test-bootstrapper.plan.md. Knowledge comes from Tree-sitter
facts and files read as data; no project code is run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent.core.capability import Capability
from agent.core.records import DocSourceRecord, RunHintRecord, TestTemplateRecord
from agent.core.types import AnalysisResult, AnalysisScope, DetectionResult, Project, RuntimeInspection, Tool, Workspace
from agent.interfaces.validator import Validator
from agent.plugins.languages.javascript import web
from projects.ui_source.parsing import call_name

if TYPE_CHECKING:
    from agent.core.revision import RevisionContext

FRAMEWORK = "express"
PACKAGE = "express"
# Guides (DOC_SOURCES): expressjs.com keeps one folder per major line on main; the migration guide per major line
# answers upgrades. Paths checked for 4x and 5x (2026-12-19).
DOC_SOURCES = (DocSourceRecord(
    framework=FRAMEWORK, package=PACKAGE, repository="expressjs/expressjs.com", ref="main",
    upgrade_path="src/content/pages/en/guide/migrating-{major}.mdx",
    topics=(("rout", "src/content/docs/en/{major}x/guide/routing.mdx"),
            ("router", "src/content/api/{major}x/api/router/index.mdx"),
            ("request", "src/content/api/{major}x/api/request/index.mdx"),
            ("respons", "src/content/api/{major}x/api/response/index.mdx"),
            ("error", "src/content/docs/en/{major}x/guide/error-handling.mdx"))),)
# Versions a real run passed on: express 4.21.2 and 5.3.0 (Node 22). The generated tests passed on a recorded base app
# and failed after one response changed (2026-12-19, scripts/javascript_templates_live_check.py).
VERIFIED_RANGE: tuple[str, str] = ("4.21", "5.4")


def _entry(context: "RevisionContext") -> str | None:
    """The file that calls ``app.listen``: what ``node <file>`` starts when there is no start script."""
    facts = context.facts("javascript")
    for module in (facts.files() if facts else []):
        if any(item.node.type == "call_expression" and call_name(item.node, item.parsed.source)[1] == "listen"
               for item in module.nodes()):
            return module.path
    return None


def run_hints(context: "RevisionContext") -> list[RunHintRecord]:
    entry = _entry(context)
    start = web.start_command(context)
    if start is None and entry is not None:
        start = f"node {entry}" if entry.endswith((".js", ".mjs", ".cjs")) else f"npx tsx {entry}"
    return web.run_hints(FRAMEWORK, context, start=start, listen_port=web.port(context.facts("javascript")))


def test_template(context: "RevisionContext") -> list[TestTemplateRecord]:
    origin = f"http://localhost:{web.port(context.facts('javascript'))}"
    return [web.node_test_template(FRAMEWORK, PACKAGE, origin, verified_range=VERIFIED_RANGE)]


class ExpressFrameworkPlugin:
    name = FRAMEWORK
    language = "javascript"
    capabilities = (Capability.ROUTE_ANALYSIS, Capability.RUN_HINTS, Capability.PROBE_HINTS,
                    Capability.CHARACTERIZATION_TESTS, Capability.DOC_SOURCES)

    def provide(self, capability: Capability, context: "RevisionContext") -> list:
        from agent.interfaces.capabilities import CapabilityUnavailable

        if capability == Capability.DOC_SOURCES:  # fixed repositories; release watch passes no context
            return list(DOC_SOURCES)

        if capability == Capability.RUN_HINTS:
            return run_hints(context)
        if capability == Capability.CHARACTERIZATION_TESTS:
            return test_template(context)
        facts = context.facts("javascript")
        if facts is None:
            raise CapabilityUnavailable("No JavaScript or TypeScript file of this revision could be read, so Express "
                                        "routes cannot be listed.")
        if capability == Capability.ROUTE_ANALYSIS:
            from agent.plugins.frameworks.express.routes import provide_routes

            return provide_routes(context, facts)
        if capability == Capability.PROBE_HINTS:
            return web.probe_hints(FRAMEWORK, context, facts)
        return []

    def detect(self, project: Project) -> DetectionResult:
        found = web.detect_package(self.name, project, PACKAGE)
        if found.confidence and web.detect_package("nestjs", project, "@nestjs/core").confidence:
            return DetectionResult(name=self.name, confidence=0.0)  # NestJS runs on Express; its plugin owns the app
        return found

    def analyze(self, workspace: Workspace) -> AnalysisResult:
        return AnalysisResult(scope=AnalysisScope(kind="routes", detail="Express routes"),
                              summary="Express detected; routes come from the route_analysis capability.")

    def inspect_runtime(self, runtime: object) -> RuntimeInspection:
        return RuntimeInspection(name=self.name, version=None, capabilities=self.capabilities, detail="")

    def get_tools(self) -> list[Tool]:
        return []

    def get_validators(self) -> list[Validator]:
        return []
