"""Next.js plugin for API routes: routes, run hints, probe hints and node:test characterization tests.

Plan: @.archcore/test-bootstrapper/implement-legacy-test-bootstrapper.plan.md. Next.js pages are client pages and
come from the React plugin's ``page_routes``; this plugin covers the HTTP API under ``app/**/route`` and
``pages/api``. No project code is run.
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

FRAMEWORK = "nextjs"
PACKAGE = "next"
# Guides (DOC_SOURCES): Next.js reorganizes its docs between minor releases, so each record names the lines whose
# layout it was checked on, at the minor line's first tag. 15.0-15.3 used other layouts and get no guides.
# Paths checked on v14.1.0, v14.2.0, v15.4.0, v15.5.0 and v16.0.0 (2026-12-19).
DOC_SOURCES = (
    DocSourceRecord(
        framework=FRAMEWORK, package=PACKAGE, repository="vercel/next.js", ref="v{major}.{minor}.0", versions=">=14.1 <15.0",
        topics=(("rout", "docs/02-app/01-building-your-application/01-routing/12-route-handlers.mdx"),
                ("handler", "docs/02-app/01-building-your-application/01-routing/12-route-handlers.mdx"),
                ("api", "docs/03-pages/01-building-your-application/01-routing/07-api-routes.mdx"))),
    DocSourceRecord(
        framework=FRAMEWORK, package=PACKAGE, repository="vercel/next.js", ref="v{major}.{minor}.0", versions=">=15.4 <17.0",
        upgrade_path="docs/01-app/02-guides/upgrading/version-{major}.mdx",
        topics=(("rout", "docs/01-app/03-api-reference/03-file-conventions/route.mdx"),
                ("handler", "docs/01-app/03-api-reference/03-file-conventions/route.mdx"),
                ("test", "docs/01-app/02-guides/testing/index.mdx"),
                ("api", "docs/02-pages/03-building-your-application/01-routing/07-api-routes.mdx"))),
)
# Versions a real run passed on: next 14.2.35 and 15.5.31 (Node 22). The generated tests passed on a recorded base app
# and failed after one response changed (2026-12-19, scripts/javascript_templates_live_check.py).
VERIFIED_RANGE: tuple[str, str] = ("14.2", "15.6")
PORT = 3000


def run_hints(context: "RevisionContext") -> list[RunHintRecord]:
    hints = web.run_hints(FRAMEWORK, context, start=None, listen_port=PORT, start_script=False)
    runner = "pnpm" if context.exists("pnpm-lock.yaml") else "yarn" if context.exists("yarn.lock") else "npm run"
    start = [RunHintRecord(framework=FRAMEWORK, kind="command", name=f"{runner} build",
                           detail="Build once per version: a production build answers the same way every time.",
                           file="package.json"),
             RunHintRecord(framework=FRAMEWORK, kind="command", name="npm start" if runner == "npm run" else f"{runner} start",
                           detail="Start the built app. Use the same database and data for base and candidate so "
                                  "responses compare.", file="package.json")]
    return [h for h in hints if h.kind != "port"] + start + [h for h in hints if h.kind == "port"]


def test_template(context: "RevisionContext") -> list[TestTemplateRecord]:
    return [web.node_test_template(FRAMEWORK, PACKAGE, f"http://localhost:{PORT}", verified_range=VERIFIED_RANGE)]


class NextFrameworkPlugin:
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
            raise CapabilityUnavailable("No TypeScript or JavaScript file of this revision could be read, so Next.js "
                                        "API routes cannot be listed.")
        if capability == Capability.ROUTE_ANALYSIS:
            from agent.plugins.frameworks.nextjs.routes import provide_routes

            return provide_routes(context, facts)
        if capability == Capability.PROBE_HINTS:
            return web.probe_hints(FRAMEWORK, context, facts)
        return []

    def detect(self, project: Project) -> DetectionResult:
        return web.detect_package(self.name, project, PACKAGE)

    def analyze(self, workspace: Workspace) -> AnalysisResult:
        return AnalysisResult(scope=AnalysisScope(kind="routes", detail="Next.js API routes"),
                              summary="Next.js detected; API routes come from the route_analysis capability.")

    def inspect_runtime(self, runtime: object) -> RuntimeInspection:
        return RuntimeInspection(name=self.name, version=None, capabilities=self.capabilities, detail="")

    def get_tools(self) -> list[Tool]:
        return []

    def get_validators(self) -> list[Validator]:
        return []
