"""NestJS framework plugin: routes, run hints, probe hints and node:test characterization tests.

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

if TYPE_CHECKING:
    from agent.core.revision import RevisionContext

FRAMEWORK = "nestjs"
PACKAGE = "@nestjs/core"
# Guides (DOC_SOURCES): docs.nestjs.com documents only the current major line on master, so an older project reads
# the newest guides; content/migration.md covers the latest upgrade. Paths checked on master (2026-12-19).
DOC_SOURCES = (DocSourceRecord(
    framework=FRAMEWORK, package=PACKAGE, repository="nestjs/docs.nestjs.com", ref="master",
    upgrade_path="content/migration.md",
    topics=(("test", "content/fundamentals/unit-testing.md"), ("assert", "content/fundamentals/unit-testing.md"),
            ("controller", "content/controllers.md"), ("rout", "content/controllers.md"),
            ("module", "content/modules.md"), ("routermodule", "content/recipes/router-module.md"),
            ("validat", "content/application/validation.md"), ("pipe", "content/pipes.md"),
            ("dto", "content/application/validation.md"))),)
# Versions a real run passed on: @nestjs/core 10.4.22 and 11.2.14 (Node 22). The generated tests passed on a recorded base app
# and failed after one response changed (2026-12-19, scripts/javascript_templates_live_check.py).
VERIFIED_RANGE: tuple[str, str] = ("10.4", "11.3")


def run_hints(context: "RevisionContext") -> list[RunHintRecord]:
    start = web.start_command(context, ("start", "start:prod", "start:dev"))  # `nest start` builds first
    return web.run_hints(FRAMEWORK, context, start=start, listen_port=web.port(context.facts("javascript")))


def test_template(context: "RevisionContext") -> list[TestTemplateRecord]:
    origin = f"http://localhost:{web.port(context.facts('javascript'))}"
    return [web.node_test_template(FRAMEWORK, PACKAGE, origin, verified_range=VERIFIED_RANGE)]


class NestFrameworkPlugin:
    name = FRAMEWORK
    language = "typescript"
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
            raise CapabilityUnavailable("No TypeScript or JavaScript file of this revision could be read, so NestJS "
                                        "routes cannot be listed.")
        if capability == Capability.ROUTE_ANALYSIS:
            from agent.plugins.frameworks.nestjs.routes import provide_routes

            return provide_routes(context, facts)
        if capability == Capability.PROBE_HINTS:
            return web.probe_hints(FRAMEWORK, context, facts)
        return []

    def detect(self, project: Project) -> DetectionResult:
        return web.detect_package(self.name, project, PACKAGE)

    def analyze(self, workspace: Workspace) -> AnalysisResult:
        return AnalysisResult(scope=AnalysisScope(kind="routes", detail="NestJS controllers"),
                              summary="NestJS detected; routes come from the route_analysis capability.")

    def inspect_runtime(self, runtime: object) -> RuntimeInspection:
        return RuntimeInspection(name=self.name, version=None, capabilities=self.capabilities, detail="")

    def get_tools(self) -> list[Tool]:
        return []

    def get_validators(self) -> list[Validator]:
        return []
