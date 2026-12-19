"""FastAPI framework plugin: routes, run hints, probe hints and pytest characterization tests.

Plan: @.archcore/test-bootstrapper/implement-legacy-test-bootstrapper.plan.md. Knowledge comes from Python facts
(``ast``) and files read as data; no project code is imported or run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent.core.capability import Capability
from agent.core.records import DocSourceRecord, RunHintRecord, TestTemplateRecord
from agent.core.types import AnalysisResult, AnalysisScope, DetectionResult, Project, RuntimeInspection, Tool, Workspace
from agent.interfaces.validator import Validator
from agent.plugins.languages.python import web

if TYPE_CHECKING:
    from agent.core.revision import RevisionContext

FRAMEWORK = "fastapi"
PACKAGE = "fastapi"
# Guides (DOC_SOURCES): FastAPI's docs at the minor line's first release tag; the release notes answer upgrades.
# Paths checked on 0.100.0, 0.115.0 and 0.168.0 (2026-12-19).
DOC_SOURCES = (DocSourceRecord(
    framework=FRAMEWORK, package=PACKAGE, repository="fastapi/fastapi", ref="{major}.{minor}.0",
    upgrade_path="docs/en/docs/release-notes.md",
    topics=(("test", "docs/en/docs/tutorial/testing.md"), ("assert", "docs/en/docs/tutorial/testing.md"),
            ("client", "docs/en/docs/tutorial/testing.md"), ("rout", "docs/en/docs/tutorial/bigger-applications.md"),
            ("path", "docs/en/docs/tutorial/path-params.md"), ("param", "docs/en/docs/tutorial/path-params.md"),
            ("body", "docs/en/docs/tutorial/body.md"), ("model", "docs/en/docs/tutorial/body.md"),
            ("validat", "docs/en/docs/tutorial/body.md"), ("databas", "docs/en/docs/tutorial/sql-databases.md"),
            ("sql", "docs/en/docs/tutorial/sql-databases.md"))),)
# Versions a real run passed on: fastapi 0.100.1 (Starlette 0.27), 0.115.14 and 0.168.3. The generated tests passed on a
# recorded base app and failed after one response changed (2026-12-19). Widen only after another run.
VERIFIED_RANGE: tuple[str, str] = ("0.100", "0.169")

_SETUP_NOTE = ("These tests call the app in process with FastAPI's TestClient (needs `httpx`; older FastAPI releases, such "
               "as 0.100, need `httpx<0.28`, whose Client still accepts `app`) and use whatever database "
               "the app's settings point to. Point them at a copy of the database the baseline was recorded on, for "
               "example with DATABASE_URL, and restore it before each run: write probes change it.")

# Redirects are not followed per request: TestClient(follow_redirects=...) needs Starlette 0.31 or later.
_REQUEST = '''def _request(client, method, path, body):
    # The Accept header replay sent, so content negotiation answers as it did for the baseline.
    options = {"headers": {"Accept": "application/json, text/html;q=0.9, */*;q=0.5"}, "follow_redirects": False}
    if body is None:
        return client.request(method, path, **options)
    if isinstance(body, str):
        return client.request(method, path, content=body, **options)
    return client.request(method, path, json=body, **options)
'''


def test_template(context: "RevisionContext") -> list[TestTemplateRecord]:
    found = web.first_app_module(context.facts("python"), "FastAPI")
    if found is None:
        return []
    module, name, factory = found
    instance = f"{name}()" if factory else name
    # Replay never follows redirects and records server errors as responses, so the client does the same.
    setup = (f"from fastapi.testclient import TestClient\n\nfrom {web.import_name(module)} import {name}\n\n"
             f"client = TestClient({instance}, raise_server_exceptions=False)\n")
    return [web.pytest_template(
        FRAMEWORK, PACKAGE, file="tests/characterization/test_{name}.py", setup=setup, request=_REQUEST,
        json_reader="response.json()", text_reader="response.text", client="client",
        run_command="python -m pytest tests/characterization", setup_note=_SETUP_NOTE,
        verified_range=VERIFIED_RANGE)]




def run_hints(context: "RevisionContext") -> list[RunHintRecord]:
    """The checklist, only when a FastAPI app is found: an ``import fastapi`` alone is no app to start."""
    found = web.first_app_module(context.facts("python"), "FastAPI")
    if found is None:
        return []
    hints = web.install_hints(FRAMEWORK, context)
    module, name, factory = found
    command = f"uvicorn {web.import_name(module)}:{name}{' --factory' if factory else ''} --port 8000"
    hints.append(RunHintRecord(framework=FRAMEWORK, kind="command", name=command,
                               detail="Start the app. Use the same database and data for base and candidate so "
                                      "responses compare.", file=module.path))
    hints.append(RunHintRecord(framework=FRAMEWORK, kind="port", name="8000",
                               detail="uvicorn listens on port 8000 unless --port is given."))
    return hints


class FastApiFrameworkPlugin:
    name = FRAMEWORK
    language = "python"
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
        facts = context.facts("python")
        if facts is None:
            raise CapabilityUnavailable("No Python file of this revision could be parsed, so FastAPI routes cannot be read.")
        if capability == Capability.ROUTE_ANALYSIS:
            from agent.plugins.frameworks.fastapi.routes import provide_routes

            return provide_routes(context, facts)
        if capability == Capability.PROBE_HINTS:
            return web.probe_hints(FRAMEWORK, context, facts, ("BaseModel",))
        return []

    def detect(self, project: Project) -> DetectionResult:
        return web.detect_package(self.name, project, PACKAGE, "fastapi")

    def analyze(self, workspace: Workspace) -> AnalysisResult:
        return AnalysisResult(scope=AnalysisScope(kind="routes", detail="FastAPI path operations"),
                              summary="FastAPI detected; routes come from the route_analysis capability.")

    def inspect_runtime(self, runtime: object) -> RuntimeInspection:
        return RuntimeInspection(name=self.name, version=None, capabilities=self.capabilities, detail="")

    def get_tools(self) -> list[Tool]:
        return []

    def get_validators(self) -> list[Validator]:
        return []
