"""Python language and framework plugins: Django, Flask and FastAPI in the regression check.

Plan: @.archcore/test-bootstrapper/implement-legacy-test-bootstrapper.plan.md. Decision:
@.archcore/test-bootstrapper/python-facts-come-from-the-standard-ast-parser.adr.md. Project code is never imported or
run; facts come from Python's own ``ast`` parser and files are read as data.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from agent import default_registry
from agent.core.capability import Capability
from agent.core.python_facts import build_facts
from agent.core.revision import RevisionContext, application_root
from agent.plugins.languages.python.web import SAME
from regression.characterize import build_bundle, template_range_note

FASTAPI = {
    "pyproject.toml": '[project]\nname = "shop"\ndependencies = ["fastapi>=0.110", "uvicorn[standard]"]\n',
    "uv.lock": 'version = 1\n\n[[package]]\nname = "shop"\nversion = "0.1.0"\nsource = { virtual = "." }\n\n[package.dev-dependencies]\ndev = [{ name = "pytest" }]\n\n[[package]]\nname = "fastapi"\nversion = "0.115.6"\nsource = { registry = "https://pypi.org/simple" }\n\n[[package]]\nname = "pytest"\nversion = "8.3.4"\nsource = { registry = "https://pypi.org/simple" }\n',
    ".env.example": "DATABASE_URL=sqlite:///shop.db\nDEBUG=1\n",
    "app/__init__.py": "",
    "app/main.py": '''from fastapi import FastAPI

from app.routers import users
from .routers.items import router as items_router

app = FastAPI()
app.include_router(users.router, prefix="/api")
app.include_router(items_router)


@app.get("/health")
def health():
    return {"status": "ok"}
''',
    "app/routers/__init__.py": "",
    "app/routers/users.py": '''from fastapi import APIRouter
from pydantic import BaseModel

PREFIX = "/users"
router = APIRouter(prefix=PREFIX)


class UserIn(BaseModel):
    name: str


@router.get("/{user_id}")
async def get_user(user_id: int):
    return {"id": user_id}


@router.post("/")
def create_user(user: UserIn):
    return user


@router.api_route("/{user_id}/ping", methods=["GET", "HEAD"])
def ping(user_id: int):
    return {}
''',
    "app/routers/items.py": '''from fastapi import APIRouter

router = APIRouter(prefix="/items")


@router.get("/{path:path}")
def item(path: str):
    return {"path": path}
''',
    "tests/test_api.py": '''from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    assert client.get("/health").status_code == 200


class TestUsers:
    def test_get(self):
        assert client.get("/api/users/1?x=1").status_code == 200
''',
}

FLASK = {
    "requirements.txt": "Flask==3.0.3\nrequests>=2\n",
    "requirements-dev.txt": "pytest==8.3.4\n",
    "app/__init__.py": '''from flask import Flask


def create_app():
    app = Flask(__name__)
    from .views import bp
    from .api import api
    app.register_blueprint(bp)
    app.register_blueprint(api, url_prefix="/api/v2")

    @app.route("/ping")
    def ping():
        return "pong"

    return app
''',
    "app/views.py": '''from flask import Blueprint

bp = Blueprint("main", __name__, url_prefix="/main")


@bp.route("/users/<int:user_id>", methods=["GET", "POST"])
def user(user_id):
    return {"id": user_id}
''',
    "app/api.py": '''from flask import Blueprint
from flask.views import MethodView

api = Blueprint("api", __name__, url_prefix="/api")


class ItemView(MethodView):
    def get(self, item_id):
        return {"id": item_id}

    def delete(self, item_id):
        return "", 204


api.add_url_rule("/items/<item_id>", view_func=ItemView.as_view("item"))


@api.get("/status")
def status():
    return {"ok": True}
''',
}

DJANGO = {
    "manage.py": '''#!/usr/bin/env python
import os
import sys

if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "mysite.settings")
    from django.core.management import execute_from_command_line
    execute_from_command_line(sys.argv)
''',
    "requirements.txt": "Django==5.0.6\n",
    "mysite/__init__.py": "",
    "mysite/settings.py": 'ROOT_URLCONF = "mysite.urls"\nSECRET_KEY = "x"\n',
    "mysite/urls.py": '''from django.urls import include, path, re_path

from polls import views as poll_views

urlpatterns = [
    path("polls/", include("polls.urls")),
    path("api/", include(([path("ping/", poll_views.ping)], "api"))),
    re_path(r"^legacy/(?P<pk>\\d+)/$", poll_views.legacy),
]
urlpatterns += [path("about/", poll_views.AboutView.as_view(), name="about")]
''',
    "polls/__init__.py": "",
    "polls/urls.py": '''from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="index"),
    path("<int:question_id>/", views.QuestionView.as_view(), name="detail"),
    path("<int:question_id>/vote/", views.vote, name="vote"),
]
''',
    "polls/views.py": '''from django.views import View
from django.views.decorators.http import require_POST, require_http_methods
from django.views.generic import TemplateView


def index(request):
    pass


@require_POST
def vote(request, question_id):
    pass


@require_http_methods(["GET"])
def ping(request):
    pass


def legacy(request, pk):
    pass


class QuestionView(View):
    def get(self, request, question_id):
        pass

    def put(self, request, question_id):
        pass


class AboutView(TemplateView):
    template_name = "about.html"
''',
    "polls/fixtures/questions.json": "[]",
    "polls/migrations/__init__.py": "",
    "polls/migrations/0001_initial.py": "",
    "polls/tests.py": '''from django.test import TestCase
from django.urls import reverse


class PollTests(TestCase):
    def test_index(self):
        self.client.get(reverse("index"))
        self.client.get("/polls/1/vote/")
''',
}


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def collect(root: Path, capability: Capability):
    return default_registry().collect(capability, RevisionContext.from_directory(root))


def routes(root: Path) -> set[tuple[tuple[str, ...], str, str | None]]:
    collection = collect(root, Capability.ROUTE_ANALYSIS)
    assert collection.status == "complete", collection.gaps
    return {(r.methods, r.path, r.handler) for r in collection.records}


# --- facts and detection -------------------------------------------------------------------------------

def test_facts_resolve_imports_and_constants_and_list_files_that_do_not_parse(tmp_path):
    write(tmp_path, {**FASTAPI, "legacy/py2.py": "print 'hello'\n", ".venv/lib/site.py": "x = 1\n"})
    facts = build_facts(RevisionContext.from_directory(tmp_path))
    main = facts.module("app.main")
    assert main.imports["items_router"] == "app.routers.items.router"   # relative import resolved
    assert main.resolve("users.router") == "app.routers.users.router"
    users = facts.module("app.routers.users")
    assert facts.string(users.constants["PREFIX"], users) == "/users"
    assert [path for path, _ in facts.errors] == ["legacy/py2.py"]
    assert "app/main.py" in facts.modules and not any(p.startswith(".venv") for p in facts.modules)


def test_frameworks_are_detected_from_root_manifests_with_locked_versions(tmp_path):
    registry = default_registry()
    for name, files, version in (("fastapi", FASTAPI, "0.115.6"), ("flask", FLASK, "3.0.3"), ("django", DJANGO, "5.0.6")):
        root = write(tmp_path / name, files)
        profile = registry.detect(RevisionContext.from_directory(root).project)
        assert [(f.name, f.version) for f in profile.frameworks] == [(name, version)]
        assert profile.runtime.name == "python"


def test_a_php_project_with_a_tooling_requirements_file_is_not_python_and_keeps_its_root(tmp_path):
    write(tmp_path, {"requirements.txt": "mkdocs==1.6.0\n", "app/composer.json": "{}", "docs/requirements.txt": "x==1\n"})
    assert application_root(tmp_path) == tmp_path / "app"          # composer.json beats a shallower requirements.txt
    write(tmp_path / "only-python", {"src/requirements.txt": "flask==3.0.3\n"})
    assert application_root(tmp_path / "only-python") == tmp_path / "only-python" / "src"


@pytest.mark.parametrize("files,root", [
    ({"requirements.txt": "flask==3.0.3\n", "app.py": "", "tests/fixtures/shop/go.mod": "module x\n"}, ""),
    ({"requirements.txt": "flask==3.0.3\n", "app.py": "", "docs/package.json": "{}", "e2e/package.json": "{}"}, ""),
    ({"api/requirements.txt": "flask==3.0.3\n", "tests/package.json": "{}"}, "api"),
    ({"main.rb": "", "Tests/fixtures/shop/package.json": "{}"}, ""),                       # nothing but a fixture's manifest
    ({"requirements.txt": "x==1\n", "web/package.json": "{}", "web/tests/a/package.json": "{}"}, "web"),
    ({"tests/requirements.txt": "flask==3.0.3\n", "tests/app.py": ""}, "tests"),           # the archive's own wrapping folder
    ({"docs/tests/package.json": "{}", "docs/composer.json": "{}"}, "docs"),
])
def test_a_manifest_of_a_test_fixture_or_the_docs_is_not_the_application(tmp_path, files, root):
    assert application_root(write(tmp_path, files)) == tmp_path / root


def test_a_python_service_with_a_fixture_project_is_read_whole(tmp_path):
    from agent.core.evidence import archive_context

    files = {"requirements.txt": "flask==3.0.3\npytest\n", "app.py": "def a():\n    return 1\n", "tests/test_app.py": "def test_a():\n    pass\n",
             "tests/fixtures/shop/go.mod": "module shop\n", "tests/fixtures/shop/main.go": "package main\n"}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as bundle:
        for name, text in files.items():
            bundle.writestr(name, text)
    with archive_context(out.getvalue(), list(files)) as context:
        assert context.root_prefix == "" and set(files) <= set(context.files)
        tests = default_registry().collect(Capability.TEST_CONVENTIONS, context)
    assert [record.file for record in tests.records] == ["tests/test_app.py"]


def test_facts_stored_for_a_fixture_folder_are_not_used_for_the_whole_project(tmp_path, monkeypatch):
    from agent.core.facts import load_facts, store_facts

    monkeypatch.setenv("FACTS_DIR", str(tmp_path / "facts"))
    whole = {"schema": "go-facts-1", "files": [{"path": "tool/run.go"}, {"path": "tests/fixtures/shop/main.go"}]}
    fixture = {"schema": "go-facts-1", "files": [{"path": "main.go"}]}
    names = frozenset({"app.py", "tool/run.go", "tests/fixtures/shop/main.go"})
    store_facts("a" * 64, "go", whole)
    store_facts("b" * 64, "go", fixture)
    assert load_facts("a" * 64, "go", names) == whole
    assert load_facts("b" * 64, "go", names) is None and load_facts("b" * 64, "go") == fixture


# --- routes --------------------------------------------------------------------------------------------

def test_fastapi_routes_follow_router_prefixes_and_include_router(tmp_path):
    assert routes(write(tmp_path, FASTAPI)) == {
        (("GET",), "/health", "app\\main\\health"),
        (("GET",), "/api/users/{user_id}", "app\\routers\\users\\get_user"),
        (("POST",), "/api/users/", "app\\routers\\users\\create_user"),
        (("GET", "HEAD"), "/api/users/{user_id}/ping", "app\\routers\\users\\ping"),
        (("GET",), "/items/{path}", "app\\routers\\items\\item"),
    }


def test_flask_routes_follow_blueprints_app_factories_and_method_views(tmp_path):
    assert routes(write(tmp_path, FLASK)) == {
        (("GET",), "/ping", "app\\__init__\\ping"),                       # route inside create_app()
        (("GET", "POST"), "/main/users/{user_id}", "app\\views\\user"),      # the blueprint's own url_prefix
        (("GET",), "/api/v2/items/{item_id}", "app\\api\\ItemView::get"),    # register_blueprint's prefix wins
        (("DELETE",), "/api/v2/items/{item_id}", "app\\api\\ItemView::delete"),
        (("GET",), "/api/v2/status", "app\\api\\status"),
    }


def test_django_routes_follow_root_urlconf_includes_and_view_methods(tmp_path):
    assert routes(write(tmp_path, DJANGO)) == {
        (("ANY",), "/polls/", "polls\\views\\index"),
        (("GET",), "/polls/{question_id}/", "polls\\views\\QuestionView::get"),
        (("PUT",), "/polls/{question_id}/", "polls\\views\\QuestionView::put"),
        (("POST",), "/polls/{question_id}/vote/", "polls\\views\\vote"),           # @require_POST
        (("GET",), "/api/ping/", "polls\\views\\ping"),                            # include((patterns, "api"))
        (("ANY",), "/legacy/{pk}/", "polls\\views\\legacy"),                       # re_path named group
        (("ANY",), "/about/", "polls\\views\\AboutView::dispatch"),                # generic view, urlpatterns +=
    }


def test_backend_routes_read_python_projects_through_plugins_and_impact_matches_function_handlers(tmp_path):
    from inspection.impact import _action_fqn
    from projects.backend_routes import backend_routes

    result = backend_routes(write(tmp_path, FASTAPI))
    assert result["framework"] == "fastapi" and not result["notes"]
    health = next(r for r in result["routes"] if r["path"] == "/health")
    assert health["action"] == "function:app\\main\\health" and health["file"] == "app/main.py"
    assert _action_fqn(health["action"]) == "app\\main\\health"
    assert _action_fqn("app\\api\\ItemView::get") == "app\\api\\ItemView::get"
    assert _action_fqn("UserController@show") == "UserController::show"     # PHP forms unchanged


# --- tests, packages, hints ------------------------------------------------------------------------------

def test_pytest_and_unittest_tests_are_listed_with_paths_url_names_and_imports(tmp_path):
    fastapi = {r.test_class: r for r in collect(write(tmp_path / "a", FASTAPI), Capability.TEST_CONVENTIONS).records}
    assert fastapi["tests.test_api"].methods == ("test_health",)
    assert set(fastapi["tests.test_api"].references) == {"/health", "app.main.app"}
    assert "/api/users/1" in fastapi["tests.test_api.TestUsers"].references     # query string dropped
    django = collect(write(tmp_path / "b", DJANGO), Capability.TEST_CONVENTIONS).records
    assert [(r.framework, r.test_class, r.methods) for r in django] == [("unittest", "polls.tests.PollTests", ("test_index",))]
    assert set(django[0].references) >= {"/polls/1/vote/", "name:index"}


def test_installed_packages_come_from_one_lockfile_or_exact_pins(tmp_path):
    uv = {(r.name, r.version, r.dev) for r in collect(write(tmp_path / "uv", FASTAPI), Capability.INSTALLED_PACKAGES).records}
    assert uv == {("fastapi", "0.115.6", False), ("pytest", "8.3.4", True)}
    poetry = write(tmp_path / "poetry", {"pyproject.toml": "[tool.poetry.dependencies]\nDjango = \"^4.2\"\n",
                                         "poetry.lock": '[[package]]\nname = "Django"\nversion = "4.2.11"\ngroups = ["main"]\n\n'
                                                        '[[package]]\nname = "pytest"\nversion = "8.0.0"\ngroups = ["dev"]\n'})
    assert {(r.name, r.version, r.dev) for r in collect(poetry, Capability.INSTALLED_PACKAGES).records} == {
        ("django", "4.2.11", False), ("pytest", "8.0.0", True)}
    pipenv = write(tmp_path / "pipenv", {"Pipfile": "[packages]\nflask = \"*\"\n", "Pipfile.lock": json.dumps(
        {"default": {"flask": {"version": "==2.3.3"}}, "develop": {"pytest": {"version": "==7.4.0"}}})})
    assert {(r.name, r.version, r.dev) for r in collect(pipenv, Capability.INSTALLED_PACKAGES).records} == {
        ("flask", "2.3.3", False), ("pytest", "7.4.0", True)}
    pins = {(r.name, r.version, r.dev) for r in collect(write(tmp_path / "pins", FLASK), Capability.INSTALLED_PACKAGES).records}
    assert pins == {("flask", "3.0.3", False), ("pytest", "8.3.4", True)}          # requests>=2 is a range, not a pin


def test_run_hints_are_a_checklist_read_from_files(tmp_path):
    def hints(files):
        return [(h.kind, h.name) for h in collect(write(tmp_path / str(len(files)), files), Capability.RUN_HINTS).records]

    assert hints(FASTAPI) == [("command", "uv sync"), ("command", "cp .env.example .env"), ("env", "DATABASE_URL"),
                              ("command", "uvicorn app.main:app --port 8000"), ("port", "8000")]
    assert ("command", "flask --app app run --port 5000") in hints(FLASK)
    assert hints(DJANGO)[1:] == [("env", "DJANGO_SETTINGS_MODULE"), ("command", "python manage.py migrate"),
                                 ("command", "python manage.py loaddata questions"),
                                 ("command", "python manage.py runserver 8000"), ("port", "8000")]


def test_probe_hints_name_fixtures_factories_and_validation_classes(tmp_path):
    files = {**FASTAPI, "tests/factories.py": "import factory\n\nclass UserFactory(factory.Factory):\n    pass\n"}
    found = [(h.kind, h.name) for h in collect(write(tmp_path / "f", files), Capability.PROBE_HINTS).records]
    assert found == [("factory", "UserFactory"), ("validation", "UserIn")]
    found = [(h.kind, h.name) for h in collect(write(tmp_path / "d", DJANGO), Capability.PROBE_HINTS).records]
    assert found == [("fixture", "questions")]


# --- characterization tests ------------------------------------------------------------------------------

RECORDED = {"status": 200, "headers": {"content-type": "application/json"}, "body_sha256": "h", "error": None,
            "body": json.dumps({"data": {"id": 1, "total": 12.0, "paid": True, "coupon": None,
                                         "note": "O'Brien \\ said \"hi\"", "items": [{"sku": "cola"}],
                                         "dotted.key": 1}}).encode()}
PROBES = [{"probe_id": "p1", "order": 0, "method": "GET", "path": "/api/orders/1", "template": "/api/orders/1",
           "headers": {}, "body": None},
          {"probe_id": "p2", "order": 1, "method": "POST", "path": "/api/orders/", "template": "/api/orders/",
           "headers": {}, "body": "{\"items\": []}"}]


@pytest.mark.parametrize("name,files", [("fastapi", FASTAPI), ("flask", FLASK), ("django", DJANGO)])
def test_templates_render_pytest_files_that_compile_and_compare_json_types(tmp_path, name, files):
    templates = collect(write(tmp_path, files), Capability.CHARACTERIZATION_TESTS).records
    assert [(t.framework, t.runner, t.language) for t in templates] == [(name, "pytest", "python")]
    check = {"check_id": "rc_0123456789abcdef", "base_revision_id": "a", "candidate_revision_id": "b",
             "report": {"routes": [], "symbols": []}}
    bundle = build_bundle(check, PROBES, {"run_id": "r", "summary": {"noise": {}}}, lambda _run, _probe: RECORDED, {},
                          templates)
    tests = next(f for f in bundle["files"] if f["kind"] == "route_tests")
    assert tests["path"] == "tests/characterization/test_RegressionCheck89Abcdef.py" and tests["tests"] == 2
    compile(tests["content"], tests["path"], "exec")                     # valid Python, quotes and escapes included
    content = tests["content"]
    assert "assert _same(data['data']['total'], 12.0)" in content         # 12.0 stays a float, not 12
    assert "assert _same(data['data']['paid'], True)" in content and "_same(data['data']['coupon'], None)" in content
    assert "assert _same(data['data']['dotted.key'], 1)" in content       # bracket paths reach dotted keys
    assert "body = json.loads('{\"items\": []}')" in content
    assert SAME in content
    namespace: dict = {}
    exec(SAME, namespace)
    assert namespace["_same"](1, 1) and not namespace["_same"](True, 1) and not namespace["_same"](12, 12.0)
    if name == "django":
        assert "def django_db_setup():" in content and "enforce_csrf_checks=True" in content
        assert templates[0].run_command == "python -m pytest --ds=mysite.settings tests/characterization"
    else:
        assert "from app" in content and templates[0].run_command == "python -m pytest tests/characterization"


def test_templates_carry_the_versions_a_real_run_passed_on(tmp_path):
    for files, package, inside, outside in ((DJANGO, "django", "5.0.6", "3.2.25"), (FLASK, "flask", "3.0.3", "1.1.4"),
                                            (FASTAPI, "fastapi", "0.115.6", "0.95.2")):
        template = collect(write(tmp_path / package, files), Capability.CHARACTERIZATION_TESTS).records[0]
        assert template.package == package and template.verified_range
        assert template_range_note(template, {package: inside}) is None
        assert "may use testing APIs that changed" in template_range_note(template, {package: outside})


def test_a_stray_framework_import_adds_no_checklist_or_template(tmp_path):
    files = {"composer.json": "{}", "scripts/report.py": "import flask\nimport django\nimport fastapi\n"}
    root = write(tmp_path, files)
    for capability in (Capability.RUN_HINTS, Capability.CHARACTERIZATION_TESTS, Capability.ROUTE_ANALYSIS):
        assert [r for r in collect(root, capability).records if r.framework in ("django", "flask", "fastapi")] == []


def test_circular_re_exports_end_without_a_definition(tmp_path):
    write(tmp_path, {"pkg/__init__.py": "from pkg.a import thing\n", "pkg/a.py": "from pkg import thing\n"})
    facts = build_facts(RevisionContext.from_directory(tmp_path))
    assert facts.definition("pkg.thing") is None


# --- read with ast, not regexes (language-fact-producers spec, rule 1) -----------------------------------

def test_an_import_named_only_in_a_comment_or_docstring_does_not_detect_a_framework(tmp_path):
    from agent.core.types import Project
    from agent.plugins.frameworks.flask.plugin import FlaskFrameworkPlugin

    quiet = write(tmp_path / "quiet", {"tool.py": '"""Ported from the old app:\nimport flask\n"""\n# from flask import Flask\nx = "import flask"\n'})
    assert FlaskFrameworkPlugin().detect(Project.from_path(quiet)).confidence == 0.0
    real = write(tmp_path / "real", {"app.py": "def make():\n    from flask import Flask\n    return Flask(__name__)\n"})
    assert FlaskFrameworkPlugin().detect(Project.from_path(real)).confidence == 0.7
    relative = write(tmp_path / "relative", {"pkg/__init__.py": "", "pkg/a.py": "from .flask import x\n"})
    assert FlaskFrameworkPlugin().detect(Project.from_path(relative)).confidence == 0.0


def test_the_settings_module_is_read_from_setdefault_or_an_environ_assignment_with_constants(tmp_path):
    from agent.plugins.frameworks.django.plugin import settings_module

    assigned = {**DJANGO, "manage.py": 'import os\nSETTINGS = "mysite.settings_prod"\n'
                                       'os.environ["DJANGO_SETTINGS_MODULE"] = SETTINGS\n'}
    assert settings_module(RevisionContext.from_directory(write(tmp_path / "a", assigned))) == "mysite.settings_prod"
    assert settings_module(RevisionContext.from_directory(write(tmp_path / "b", DJANGO))) == "mysite.settings"
    commented = {**DJANGO, "manage.py": '# os.environ.setdefault("DJANGO_SETTINGS_MODULE", "old.settings")\nimport os\n'}
    assert settings_module(RevisionContext.from_directory(write(tmp_path / "c", commented))) is None


def test_setup_py_requirements_come_from_the_setup_call_only(tmp_path):
    from agent.plugins.languages.python.web import setup_py_requirements

    text = '''from setuptools import setup

BASE = ["Flask>=2.3", "requests[socks]==2.31"]
NOTE = "pinned django==1.0 in the old docs"

setup(
    name="shop",
    install_requires=BASE + [],
    extras_require={"dev": ["pytest>=8"], "docs": ["mkdocs"]},
)
'''
    # Constants and + are followed; the string mentioning django outside setup() is not a requirement.
    assert setup_py_requirements(text) == {"flask", "requests", "pytest", "mkdocs"}
    assert setup_py_requirements(text.replace("BASE + []", '["gunicorn"]')) == {"gunicorn", "pytest", "mkdocs"}
    assert setup_py_requirements("setup(install_requires=[") == set()          # does not parse: nothing guessed


def test_python_frameworks_name_their_guides_without_a_revision():
    from agent.core.records import DocSourceRecord
    from knowledge.providers.doc_source import ref_for, topic_files

    by_name = {p.name: p for p in default_registry().frameworks.values()}
    for name, package, ref in (("django", "django", "stable/5.2.x"), ("flask", "flask", "3.1.0"), ("fastapi", "fastapi", "0.115.0")):
        [source] = by_name[name].provide(Capability.DOC_SOURCES, None)   # release watch passes no context
        assert isinstance(source, DocSourceRecord) and source.package == package
        assert ref_for(source, tuple(int(x) for x in ref.replace("stable/", "").replace(".x", ".0").split("."))) == ref
        assert topic_files(source, "testing the client")


DRF = {
    "manage.py": DJANGO["manage.py"],
    "requirements.txt": "Django==5.0.6\ndjangorestframework==3.15.2\n",
    "mysite/__init__.py": "",
    "mysite/settings.py": 'ROOT_URLCONF = "mysite.urls"\n',
    "mysite/urls.py": '''from django.urls import include, path

from shop.api import router, flat

urlpatterns = [path("api/", include(router.urls))]
urlpatterns += flat.urls
''',
    "shop/__init__.py": "",
    "shop/api.py": '''from rest_framework import mixins, routers, viewsets
from rest_framework.decorators import action

from .base import AuditedViewSet


class OrderViewSet(viewsets.ModelViewSet):
    lookup_field = "number"

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, number=None):
        pass

    @action(detail=False)
    def recent(self, request):
        pass


class TagViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    pass


class NoteViewSet(AuditedViewSet):
    def destroy(self, request, pk=None):
        pass


router = routers.DefaultRouter()
router.register(r"orders", OrderViewSet, basename="order")
router.register("tags", TagViewSet, basename="tag")

flat = routers.SimpleRouter(trailing_slash=False)
flat.register("notes", NoteViewSet, basename="note")
''',
    "shop/base.py": '''from rest_framework import viewsets


class AuditedViewSet(viewsets.ReadOnlyModelViewSet):
    lookup_url_kwarg = "note_id"
''',
}


def test_drf_routers_expand_registered_viewsets_like_drf(tmp_path):
    found = routes(write(tmp_path, DRF))
    assert found == {
        (("GET",), "/api/", None),                                                     # DefaultRouter's API root
        (("GET",), "/api/orders/", "shop\\api\\OrderViewSet::list"),
        (("POST",), "/api/orders/", "shop\\api\\OrderViewSet::create"),
        (("GET",), "/api/orders/{number}/", "shop\\api\\OrderViewSet::retrieve"),
        (("PUT",), "/api/orders/{number}/", "shop\\api\\OrderViewSet::update"),
        (("PATCH",), "/api/orders/{number}/", "shop\\api\\OrderViewSet::partial_update"),
        (("DELETE",), "/api/orders/{number}/", "shop\\api\\OrderViewSet::destroy"),
        (("POST",), "/api/orders/{number}/cancel/", "shop\\api\\OrderViewSet::cancel"),
        (("GET",), "/api/orders/recent/", "shop\\api\\OrderViewSet::recent"),
        (("GET",), "/api/tags/", "shop\\api\\TagViewSet::list"),                      # a mixin brings only list
        (("GET",), "/notes", "shop\\api\\NoteViewSet::list"),                          # no trailing slash
        (("GET",), "/notes/{note_id}", "shop\\api\\NoteViewSet::retrieve"),            # lookup from a project base
        (("DELETE",), "/notes/{note_id}", "shop\\api\\NoteViewSet::destroy"),
    }
