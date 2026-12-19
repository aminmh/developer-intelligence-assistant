"""Django framework plugin: URL patterns, run hints, probe hints and pytest-django characterization tests.

Plan: @.archcore/test-bootstrapper/implement-legacy-test-bootstrapper.plan.md. Knowledge comes from Python facts
(``ast``) and files read as data; no project code is imported or run, and ``manage.py`` is only read.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

from agent.core.capability import Capability
from agent.core.python_facts import argument, call_name, dotted
from agent.core.records import DocSourceRecord, RunHintRecord, TestTemplateRecord
from agent.core.types import AnalysisResult, AnalysisScope, DetectionResult, Project, RuntimeInspection, Tool, Workspace
from agent.interfaces.validator import Validator
from agent.plugins.languages.python import web

if TYPE_CHECKING:
    from agent.core.revision import RevisionContext

FRAMEWORK = "django"
PACKAGE = "django"
# Guides (DOC_SOURCES): Django's docs live in its own repository, one branch per minor line; release notes per
# major line answer upgrades. Paths checked on stable/4.2.x, 5.2.x and 6.0.x (2026-12-19).
DOC_SOURCES = (DocSourceRecord(
    framework=FRAMEWORK, package=PACKAGE, repository="django/django", ref="stable/{major}.{minor}.x",
    upgrade_path="docs/releases/{major}.0.txt",
    topics=(("test", "docs/topics/testing/tools.txt"), ("assert", "docs/topics/testing/tools.txt"),
            ("client", "docs/topics/testing/tools.txt"), ("rout", "docs/topics/http/urls.txt"),
            ("url", "docs/topics/http/urls.txt"), ("view", "docs/topics/http/views.txt"),
            ("form", "docs/topics/forms/index.txt"), ("validat", "docs/ref/validators.txt"),
            ("model", "docs/topics/db/models.txt"), ("fixture", "docs/howto/initial-data.txt"),
            ("seed", "docs/howto/initial-data.txt"))),)
# Versions a real run passed on: Django 4.2.30, 5.2.20 and 6.1.4 (pytest-django 4.14). The generated tests passed on a
# recorded base app and failed after one response changed (2026-12-19). Widen only after another run.
VERIFIED_RANGE: tuple[str, str] = ("4.2", "6.2")
_SETTINGS = "DJANGO_SETTINGS_MODULE"

_REQUEST = '''def _request(client, method, path, body):
    headers = {"HTTP_ACCEPT": "application/json, text/html;q=0.9, */*;q=0.5"}  # as replay sent it
    if body is None:
        return client.generic(method, path, **headers)
    data = body if isinstance(body, str) else json.dumps(body)
    return client.generic(method, path, data=data, content_type="application/json", **headers)
'''

# pytest-django normally creates an empty test database; overriding ``django_db_setup`` uses the configured one,
# which must be the copy the baseline was recorded on. ``django_db`` still wraps each test in a transaction that
# is rolled back. CSRF checks stay on and server errors come back as 500s, as they did over HTTP during replay.
_SETUP = '''from django.test import Client

pytestmark = pytest.mark.django_db


@pytest.fixture(scope="session")
def django_db_setup():
    """Use the database the settings name (the copy the baseline was recorded on); create no test database."""


@pytest.fixture
def api_client():
    return Client(enforce_csrf_checks=True, raise_request_exception=False)
'''


def settings_module(context: "RevisionContext") -> str | None:
    """``DJANGO_SETTINGS_MODULE`` as ``manage.py`` (or ``wsgi.py``/``asgi.py``) sets it, from Python facts; never run.

    Both ``os.environ.setdefault("DJANGO_SETTINGS_MODULE", ...)`` and ``os.environ["DJANGO_SETTINGS_MODULE"] = ...``
    count; the value may be a literal or a module-level constant.
    """
    facts = context.facts("python")
    if facts is None:
        return None
    for path in ["manage.py", *sorted(p for p in context.files if p.endswith(("/wsgi.py", "/asgi.py")))]:
        module = facts.modules.get(path)
        if module is None:
            continue
        for node in ast.walk(module.tree):
            value = None
            if isinstance(node, ast.Call) and (call_name(node) or "").endswith("environ.setdefault") \
                    and facts.string(argument(node, 0), module) == _SETTINGS:
                value = argument(node, 1)
            elif isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Subscript) and (dotted(target.value) or "").endswith("environ")
                    and facts.string(target.slice, module) == _SETTINGS for target in node.targets):
                value = node.value
            settings = facts.string(value, module) if value is not None else None
            if settings:
                return settings
    return None


def test_template(context: "RevisionContext") -> list[TestTemplateRecord]:
    settings = settings_module(context)
    if settings is None and not context.exists("manage.py"):
        return []  # an ``import django`` alone is no project to test
    settings = settings or "<settings module>"
    note = (f"These tests need pytest-django. They use the database that {settings} configures and create no test "
            "database, so point that configuration at a copy of the database the baseline was recorded on. Each test "
            "runs in a transaction that is rolled back.")
    return [web.pytest_template(
        FRAMEWORK, PACKAGE, file="tests/characterization/test_{name}.py", setup=_SETUP, request=_REQUEST,
        json_reader="json.loads(response.content)", text_reader='response.content.decode("utf-8", "replace")',
        client="api_client", fixture="api_client",
        run_command=f"python -m pytest --ds={settings} tests/characterization", setup_note=note,
        verified_range=VERIFIED_RANGE)]


def run_hints(context: "RevisionContext") -> list[RunHintRecord]:
    def hint(kind: str, name: str, detail: str, file: str = "") -> RunHintRecord:
        return RunHintRecord(framework=FRAMEWORK, kind=kind, name=name, detail=detail, file=file)

    settings = settings_module(context)
    if settings is None and not context.exists("manage.py"):
        return []  # an ``import django`` alone is no project to start
    hints = web.install_hints(FRAMEWORK, context)
    if settings:
        hints.append(hint("env", "DJANGO_SETTINGS_MODULE", f"manage.py uses {settings}; set it when starting the app "
                                                            "another way.", "manage.py"))
    if any("/migrations/" in f"/{path}" for path in context.files):
        hints.append(hint("command", "python manage.py migrate", "Create the schema.", "manage.py"))
    fixtures = sorted({p.rsplit("/", 1)[-1].rsplit(".", 1)[0] for p in context.files
                       if "/fixtures/" in f"/{p}" and p.endswith((".json", ".yaml", ".yml", ".xml"))})
    if fixtures:
        hints.append(hint("command", "python manage.py loaddata " + " ".join(fixtures[:10]),
                          "Load the same data for base and candidate so responses compare."))
    hints.append(hint("command", "python manage.py runserver 8000", "Start the development server.", "manage.py"))
    hints.append(hint("port", "8000", "runserver listens on port 8000 unless another port is given."))
    return hints


class DjangoFrameworkPlugin:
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
            raise CapabilityUnavailable("No Python file of this revision could be parsed, so Django URLs cannot be read.")
        if capability == Capability.ROUTE_ANALYSIS:
            from agent.plugins.frameworks.django.routes import provide_routes

            return provide_routes(context, facts)
        if capability == Capability.PROBE_HINTS:
            return web.probe_hints(FRAMEWORK, context, facts, ("Form", "ModelForm", "Serializer", "ModelSerializer"))
        return []

    def detect(self, project: Project) -> DetectionResult:
        return web.detect_package(self.name, project, PACKAGE, "django", extra_markers=("manage.py",))

    def analyze(self, workspace: Workspace) -> AnalysisResult:
        return AnalysisResult(scope=AnalysisScope(kind="routes", detail="Django URL patterns"),
                              summary="Django detected; routes come from the route_analysis capability.")

    def inspect_runtime(self, runtime: object) -> RuntimeInspection:
        return RuntimeInspection(name=self.name, version=None, capabilities=self.capabilities, detail="")

    def get_tools(self) -> list[Tool]:
        return []

    def get_validators(self) -> list[Validator]:
        return []
