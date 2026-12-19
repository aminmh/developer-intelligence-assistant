"""Flask framework plugin: routes, run hints, probe hints and pytest characterization tests.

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

FRAMEWORK = "flask"
PACKAGE = "flask"
# Guides (DOC_SOURCES): Flask's docs at the minor line's first release tag (3.1 has no branch); CHANGES.rst answers
# upgrades. Paths checked on 2.3.0, 3.0.0 and 3.1.0 (2026-12-19).
DOC_SOURCES = (DocSourceRecord(
    framework=FRAMEWORK, package=PACKAGE, repository="pallets/flask", ref="{major}.{minor}.0", upgrade_path="CHANGES.rst",
    topics=(("test", "docs/testing.rst"), ("assert", "docs/testing.rst"), ("client", "docs/testing.rst"),
            ("fixture", "docs/testing.rst"), ("rout", "docs/quickstart.rst"), ("url", "docs/quickstart.rst"),
            ("view", "docs/views.rst"), ("blueprint", "docs/blueprints.rst"), ("form", "docs/patterns/wtforms.rst"),
            ("validat", "docs/patterns/wtforms.rst"))),)
# Versions a real run passed on: Flask 2.3.3 (Werkzeug 2.3) and 3.1.3. The generated tests passed on a
# recorded base app and failed after one response changed (2026-12-19). Widen only after another run.
VERIFIED_RANGE: tuple[str, str] = ("2.3", "3.2")

_SETUP_NOTE = ("These tests call the app in process with Flask's test client and use whatever database the app's "
               "configuration points to. Point it at a copy of the database the baseline was recorded on (for example "
               "with DATABASE_URL or the app's config file) and restore it before each run: write probes change it.")

_REQUEST = '''def _request(client, method, path, body):
    headers = {"Accept": "application/json, text/html;q=0.9, */*;q=0.5"}  # as replay sent it
    if body is None:
        return client.open(path, method=method, headers=headers)
    if isinstance(body, str):
        return client.open(path, method=method, data=body, headers=headers)
    return client.open(path, method=method, json=body, headers=headers)
'''


def test_template(context: "RevisionContext") -> list[TestTemplateRecord]:
    found = web.first_app_module(context.facts("python"), "Flask")
    if found is None:
        return []
    module, name, factory = found
    # The test client follows no redirects by default, as replay; TESTING stays off so errors become 500s, as recorded.
    instance = f"_app = {name}()" if factory else f"_app = {name}"
    setup = f"from {web.import_name(module)} import {name}\n\n{instance}\nclient = _app.test_client()\n"
    return [web.pytest_template(
        FRAMEWORK, PACKAGE, file="tests/characterization/test_{name}.py", setup=setup, request=_REQUEST,
        json_reader="json.loads(response.get_data(as_text=True))", text_reader="response.get_data(as_text=True)",
        client="client", run_command="python -m pytest tests/characterization", setup_note=_SETUP_NOTE,
        verified_range=VERIFIED_RANGE)]


def run_hints(context: "RevisionContext") -> list[RunHintRecord]:
    """The checklist, only when a Flask app is found: an ``import flask`` alone is no app to start."""
    found = web.first_app_module(context.facts("python"), "Flask")
    if found is None:
        return []
    hints = web.install_hints(FRAMEWORK, context)
    module = found[0]
    hints.append(RunHintRecord(framework=FRAMEWORK, kind="command",
                               name=f"flask --app {web.import_name(module)} run --port 5000",
                               detail="Start the app. Use the same database and data for base and candidate so "
                                      "responses compare.", file=module.path))
    hints.append(RunHintRecord(framework=FRAMEWORK, kind="port", name="5000",
                               detail="`flask run` listens on port 5000 unless --port is given."))
    return hints


class FlaskFrameworkPlugin:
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
            raise CapabilityUnavailable("No Python file of this revision could be parsed, so Flask routes cannot be read.")
        if capability == Capability.ROUTE_ANALYSIS:
            from agent.plugins.frameworks.flask.routes import provide_routes

            return provide_routes(context, facts)
        if capability == Capability.PROBE_HINTS:
            return web.probe_hints(FRAMEWORK, context, facts, ("Form", "FlaskForm", "Schema", "BaseModel"))
        return []

    def detect(self, project: Project) -> DetectionResult:
        return web.detect_package(self.name, project, PACKAGE, "flask")

    def analyze(self, workspace: Workspace) -> AnalysisResult:
        return AnalysisResult(scope=AnalysisScope(kind="routes", detail="Flask URL rules"),
                              summary="Flask detected; routes come from the route_analysis capability.")

    def inspect_runtime(self, runtime: object) -> RuntimeInspection:
        return RuntimeInspection(name=self.name, version=None, capabilities=self.capabilities, detail="")

    def get_tools(self) -> list[Tool]:
        return []

    def get_validators(self) -> list[Validator]:
        return []
