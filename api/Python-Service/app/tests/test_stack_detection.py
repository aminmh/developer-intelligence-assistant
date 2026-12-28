"""Stack detection by AI, checked before use. Spec: .archcore/linked-repositories/linked-repositories.spec.md"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from agent_tools.source import SourceRoot
from projects.stack import decision, extract, service
from projects.stack.evidence import collect
from projects.stack.model import StackUnavailable
from projects.stack.readers import request_readers, route_readers
from projects.stack.store import StackStore

SHOP = {
    "backend/composer.json": '{"require": {"laravel/framework": "^12"}}', "backend/routes/api.php": "<?php\n",
    "web/package.json": '{"dependencies": {"vue": "^3"}, "version": "1.0.0"}', "web/src/main.ts": "import { createApp } from 'vue';\ncreateApp();\n",
    ".env": "SECRET=abc",
}
BACK = {"root": "backend", "role": "backend", "language": "PHP", "framework": "Laravel", "routes_reader": "laravel", "requests_reader": None,
        "confidence": 0.95, "evidence": ["backend/composer.json"], "reason": "Requires the framework."}
FRONT = {"root": "web", "role": "frontend", "language": "TypeScript", "framework": "Vue", "routes_reader": None, "requests_reader": "vue",
         "confidence": 0.9, "evidence": ["web/package.json"], "reason": "Depends on it."}


def source(root: Path, files: dict[str, str]) -> SourceRoot:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return SourceRoot(path=root, origin="revision")


class Model:
    """Answers with the given objects in turn, and keeps what it was asked."""

    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def __call__(self, prompt, **options):
        assert options["provider"] == "remote" and options["fallback_to_local"] is False
        self.prompts.append(prompt)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer), "stand-in", "remote"


@pytest.fixture
def store(tmp_path):
    return StackStore(tmp_path / "stack.sqlite")


@pytest.fixture(autouse=True)
def allowed(monkeypatch):
    projects = {"shop"}
    monkeypatch.setattr("infra.remote_consent.remote_source_allowed", lambda project_id: project_id in projects)
    return projects


def test_a_repository_with_two_applications_is_asked_once(tmp_path, store):
    shop, model = source(tmp_path / "shop", SHOP), Model({"applications": [FRONT, BACK]})
    found = service.stack_of("shop", shop, store=store, model_call=model)
    assert (found["status"], found["decided_by"], [(item["root"], item["role"]) for item in found["applications"]]) == (
        "decided", "ai", [("backend", "backend"), ("web", "frontend")])
    (tmp_path / "shop/web/src/cart.ts").write_text("export {}")                 # more code is not new evidence
    (tmp_path / "shop/backend/routes/api.php").write_text("<?php\n// changed\n")
    assert service.stack_of("shop", shop, store=store, model_call=model) == found and len(model.prompts) == 1
    assert "abc" not in model.prompts[0] and ".env" not in model.prompts[0]         # secret files are not even named
    model.answers.append({"applications": [BACK]})
    (tmp_path / "shop/web/package.json").write_text('{"dependencies": {"react": "^19"}}')
    service.stack_of("shop", shop, store=store, model_call=model)
    assert len(model.prompts) == 2


def test_a_folder_may_be_cited_beside_a_file(tmp_path, store):
    model = Model({"applications": [{**BACK, "evidence": ["backend/composer.json", "backend/routes/"]}]})
    assert service.stack_of("shop", source(tmp_path / "shop", SHOP), store=store, model_call=model)["status"] == "decided"


@pytest.mark.parametrize("change, why", [
    ({"root": "server"}, "no folder"), ({"evidence": ["backend/artisan"]}, "no file"), ({"evidence": []}, "Name the files"), ({"evidence": ["backend/routes/"]}, "at least one file"),
    ({"routes_reader": "rails"}, "not a routes_reader"), ({"requests_reader": "vue"}, "has no requests_reader"),
    ({"role": "api"}, "role"), ({"confidence": "high"}, "confidence"),
])
def test_an_invented_answer_is_refused_and_asked_again_with_the_reason(tmp_path, store, change, why):
    shop = source(tmp_path / "shop", SHOP)
    model = Model({"applications": [{**BACK, **change}]}, {"applications": [BACK]})
    assert service.stack_of("shop", shop, store=store, model_call=model)["applications"][0]["root"] == "backend"
    assert why in model.prompts[1]
    stubborn = Model(*[{"applications": [{**BACK, **change}]}] * decision.ATTEMPTS)
    with pytest.raises(StackUnavailable, match="refused"):
        service.stack_of("shop", shop, store=StackStore(tmp_path / "other.sqlite"), model_call=stubborn)


def test_without_consent_nothing_is_sent(tmp_path, store, allowed):
    allowed.clear()
    model = Model()
    with pytest.raises(StackUnavailable, match="does not allow"):
        service.stack_of("shop", source(tmp_path / "shop", SHOP), store=store, model_call=model)
    assert model.prompts == []


def test_when_the_model_cannot_be_asked_the_last_decision_is_used_only_while_it_still_fits(tmp_path, store):
    shop = source(tmp_path / "shop", SHOP)
    service.stack_of("shop", shop, store=store, model_call=Model({"applications": [BACK]}))
    (tmp_path / "shop/web/package.json").write_text("{}")
    found = service.stack_of("shop", shop, store=store, model_call=Model(TimeoutError()))
    assert found["applications"][0]["root"] == "backend" and "last detected stack" in found["note"]
    (tmp_path / "shop/backend/composer.json").unlink()
    with pytest.raises(StackUnavailable, match="did not answer"):
        service.stack_of("shop", shop, store=store, model_call=Model(TimeoutError()))


def test_an_operators_choice_wins_until_its_folder_is_gone(tmp_path, store):
    shop = source(tmp_path / "shop", SHOP)
    service.stack_of("shop", shop, store=store, model_call=Model({"applications": [FRONT, BACK]}))
    chosen = {"root": "backend", "role": "backend", "routes_reader": "symfony"}
    found = service.choose_stack("shop", shop, [chosen], user="alice", store=store)
    assert (found["decided_by"], found["status"], found["applications"][0]["routes_reader"]) == ("operator", "decided", "symfony")
    assert service.stack_of("shop", shop, store=store, model_call=Model()) == found
    with pytest.raises(ValueError, match="no folder"):
        service.choose_stack("shop", shop, [{**chosen, "root": "../etc"}], store=store)
    assert service.choose_stack("shop", shop, None, store=store)["decided_by"] == "ai"
    service.choose_stack("shop", shop, [{**chosen, "root": "web"}], store=store)
    for file in (tmp_path / "shop/web").rglob("*.*"):
        file.unlink()
    assert service.stack_of("shop", shop, store=store, model_call=Model({"applications": [BACK]}))["decided_by"] == "ai"


def test_a_low_confidence_is_not_relied_on(tmp_path, store):
    shop = source(tmp_path / "shop", SHOP)
    stack = service.stack_of("shop", shop, store=store, model_call=Model({"applications": [{**FRONT, "confidence": 0.4}, BACK]}))
    assert stack["status"] == "unsure"
    assert [item["root"] for item in service.application_for(stack, "backend")] == ["backend"]     # the sure part still works
    with pytest.raises(StackUnavailable, match="not sure"):
        service.application_for(stack, "frontend")


def test_the_layer_names_no_framework():
    names = {part for name in (*route_readers(), *request_readers()) for part in re.split(r"\W", name)} | {"rails", "spring", "gin"}
    package = Path(decision.__file__).parent
    found = {(path.name, name) for path in package.glob("*.py") for name in names
             if re.search(rf"\b{re.escape(name)}\b", path.read_text(), re.IGNORECASE)}
    assert found == set()
    assert {"laravel", "symfony", "django"} <= set(route_readers()) and {"vue", "angular"} <= set(request_readers())


# ── applications without a reader ────────────────────────────────────────────

RUBY = {"Gemfile": "gem 'sinatra'\n", "app.rb": "require 'sinatra'\n\nnamespace '/api' do\n  get '/orders/:id' do\n  end\nend\n", "README.md": "GET /api/invoices"}
APP = {"root": "", "role": "backend", "framework": "Sinatra", "language": "Ruby", "routes_reader": None, "requests_reader": None}


def item(**change):
    return {"method": "GET", "path": "/api/orders/{id}", "file": "app.rb", "line": 4, "built_from": [{"file": "app.rb", "line": 3}], "name": "block", **change}


def test_a_route_is_kept_only_when_its_lines_show_it(tmp_path, store):
    ruby = source(tmp_path / "ruby", RUBY)
    bad = [item(built_from=[]), item(path="/api/refunds"), item(line=99), item(file="gone.rb"), item(path="api/orders"), item(method="FETCH ME"),
           item(path="/api/order/{id}")]
    model = Model({"files": ["app.rb", "gone.rb"]}, {"items": [item(), *bad]})
    found = extract.extract("shop", ruby, APP, extract.ROUTES, store=store, model_call=model)
    assert found["items"] == [{"method": "GET", "path": "/api/orders/{id}", "file": "app.rb", "line": 4, "name": "block"}]
    assert found["notes"] == ["7 results were dropped, because the cited lines do not show the address."]
    assert "README.md" not in model.prompts[0]
    assert extract.extract("shop", ruby, APP, extract.ROUTES, store=store, model_call=model) == found and len(model.prompts) == 2


def test_extraction_needs_consent_and_reports_a_silent_model(tmp_path, store, allowed):
    ruby = source(tmp_path / "ruby", RUBY)
    with pytest.raises(StackUnavailable, match="did not answer"):
        extract.extract("shop", ruby, APP, extract.ROUTES, store=store, model_call=Model({"files": ["app.rb"]}, TimeoutError()))
    allowed.clear()
    model = Model()
    with pytest.raises(StackUnavailable, match="does not allow"):
        extract.extract("shop", ruby, APP, extract.REQUESTS, store=store, model_call=model)
    assert model.prompts == []


def test_evidence_is_the_same_for_the_same_source(tmp_path):
    assert collect(source(tmp_path / "a", SHOP)) == collect(source(tmp_path / "b", SHOP))


def test_routes_are_read_from_the_manifest_above_a_decided_source_folder(tmp_path):
    """Seen with the real model: it names `app/`, but `from app.routers` and the prefix only resolve from the folder above."""
    from projects.backend_routes import backend_routes

    source(tmp_path / "py", {
        "pyproject.toml": '[project]\ndependencies = ["fastapi"]\n', "app/__init__.py": "", "app/routers/__init__.py": "",
        "app/main.py": "from fastapi import FastAPI\nfrom app.routers import orders\napp = FastAPI()\napp.include_router(orders.router, prefix='/api')\n",
        "app/routers/orders.py": "from fastapi import APIRouter\nrouter = APIRouter(prefix='/orders')\n@router.get('/{id}')\ndef show(id: int): ...\n"})
    routes = backend_routes(tmp_path / "py", application=("app", "fastapi"))["routes"]
    assert [(route["method"], route["path"], route["file"]) for route in routes] == [("GET", "/api/orders/{id}", "app/routers/orders.py")]


def test_a_reader_that_is_not_a_name_is_refused_and_asked_again(tmp_path, store):
    model = Model({"applications": [{**BACK, "routes_reader": ["laravel"]}]}, {"applications": [BACK]})
    found = service.stack_of("shop", source(tmp_path / "shop", SHOP), store=store, model_call=model)
    assert found["applications"][0]["routes_reader"] == "laravel" and "not a routes_reader" in model.prompts[1]


def test_an_answer_that_was_cut_off_is_never_stored_as_nothing(tmp_path, store):
    """The JSON parser then returns the last whole object inside the answer: one item, without the list."""
    ruby = source(tmp_path / "ruby", RUBY)
    ask = lambda model: extract.extract("shop", ruby, APP, extract.ROUTES, store=store, model_call=model)   # noqa: E731
    for cut in ({"file": "app.rb", "line": 4}, {"files": "app.rb"}):
        with pytest.raises(StackUnavailable, match="no readable answer"):
            ask(Model(cut))
    with pytest.raises(StackUnavailable, match="no readable answer"):
        ask(Model({"files": ["app.rb"]}, item()))
    model = Model({"items": [item()]})
    assert [route["path"] for route in ask(model)["items"]] == ["/api/orders/{id}"] and len(model.prompts) == 1


def test_a_batch_that_was_cut_off_is_asked_in_halves(tmp_path, store):
    two = source(tmp_path / "two", {"a.rb": "get '/orders' do\n", "b.rb": "get '/carts' do\n"})
    route = lambda name, file: {"method": "GET", "path": name, "file": file, "line": 1}   # noqa: E731
    ask = lambda model: extract.extract("shop", two, APP, extract.ROUTES, store=store, model_call=model)   # noqa: E731
    model = Model({"files": ["a.rb", "b.rb"]}, route("/carts", "b.rb"), {"items": [route("/orders", "a.rb")]}, route("/carts", "b.rb"))
    found = ask(model)
    assert [entry["path"] for entry in found["items"]] == ["/orders"]
    assert found["incomplete"] == found["notes"] and "1 file(s) could not be read this time" in found["notes"][0]
    again = Model({"items": [route("/carts", "b.rb")]})                                     # only the half that is missing
    found = ask(again)
    assert ([entry["path"] for entry in found["items"]], found["incomplete"], len(again.prompts)) == (["/orders", "/carts"], [], 1)


def test_files_beyond_the_limit_are_said_to_be_unread(tmp_path, store, monkeypatch):
    monkeypatch.setattr(extract, "MAX_PICKED", 1)
    two = source(tmp_path / "two", {"a.rb": "get '/orders' do\n", "b.rb": "get '/carts' do\n"})
    model = Model({"files": ["a.rb", "b.rb"]}, {"items": []})
    assert extract.extract("shop", two, APP, extract.ROUTES, store=store, model_call=model)["incomplete"] == ["Only the 1 most likely of 2 source files were read."]
