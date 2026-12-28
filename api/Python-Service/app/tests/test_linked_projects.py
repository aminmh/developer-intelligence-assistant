"""Two projects linked as front end and back end. Spec: .archcore/linked-repositories/linked-repositories.spec.md"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from agent_tools.source import SourceRoot
from api_contracts.store import ContractStore
from projects.frontend.linked import linked_projects, match_summary
from projects.frontend.linked_code import LinkedCode
from projects.stack.service import choose_stack
from projects.stack.store import StackStore
from tests.test_backend_routes import LARAVEL, write
from tests.test_frontend_handlers import CONTROLLERS


@pytest.fixture
def store(tmp_path):
    return ContractStore(tmp_path / "store")


def rows(project_id, store):
    return [(row["project_id"], row["role"], row["matched_by"], row["removable"]) for row in linked_projects(project_id, store)]


def test_both_sides_see_an_operators_link(store):
    store.link("web", "api", user="alice")
    assert rows("web", store) == [("api", "provider", "matched_by_path", True)]
    assert rows("api", store) == [("web", "consumer", "matched_by_path", True)]
    assert rows("other", store) == []


def test_a_contracts_owner_sees_its_consumers_without_being_attached(store):
    source = store.create_source("api", "upload", "Orders API", {}, None)
    store.attach(source["source_id"], "web", "consumer")
    assert rows("web", store) == [("api", "provider", "contract owner", False)]
    assert rows("api", store) == [("web", "consumer", "contract owner", False)]
    store.link("web", "api", user="alice")                      # the link stays removable beside the contract
    assert rows("web", store) == [("api", "provider", "matched_by_path", True)]


def linked_code(tmp_path, monkeypatch, *, web_calls, applications=None):
    """A `web` front end whose requests are given, and an `api` back end in Laravel; `old` was never indexed."""
    root = write(tmp_path / "api", LARAVEL | CONTROLLERS)
    write(tmp_path / "web", {"package.json": "{}"})
    (tmp_path / "cache").mkdir(exist_ok=True)
    stacks = StackStore(tmp_path / "stack.sqlite")
    sources = {"api": SourceRoot(path=root, origin="revision"), "web": SourceRoot(path=tmp_path / "web", origin="revision")}
    chosen = applications or {"api": {"root": "", "role": "backend", "routes_reader": "laravel"}, "web": {"root": "", "role": "frontend", "requests_reader": "vue"}}
    for name, application in chosen.items():
        choose_stack(name, sources[name], [application], store=stacks)
    revision = lambda name, revision_id=None: {"revision_id": f"rev_{name}", "state": "ready", "commit_sha": name * 8} if name in sources else None
    monkeypatch.setattr("projects.frontend.service.ui_map_for_revision", lambda name, *_args, **_options: {"http_calls": web_calls, "components": [], "routes": []})
    return LinkedCode(registry=SimpleNamespace(latest_ready=revision, project_revisions=lambda _name: [], get_by_revision_id=revision), cache_dir=tmp_path / "cache", stack_store=stacks,
                      source_resolver=lambda context: sources[context.project_id])


def test_a_match_counts_certain_possible_and_unreadable_requests(tmp_path, monkeypatch, store):
    calls = [{"id": 0, "method": "GET", "url": "/api/v1/orders"}, {"id": 1, "method": "GET", "url": "/api/v1/nothing"}, {"id": 2, "method": "GET", "url": None}]
    code = linked_code(tmp_path, monkeypatch, web_calls=calls)
    store.link("web", "api"), store.link("web", "old")
    found = match_summary("web", "api", store=store, code=code)
    assert (found["available"], found["requests"], found["matched"], found["possible"], found["unresolved_requests"], found["found_by_ai"]) == (True, 2, 1, 0, 1, False)
    missing = match_summary("web", "old", store=store, code=code)
    assert (missing["available"], missing["reason"], missing["unread_project_id"]) == (False, "It has no indexed revision yet.", "old") and "matched" not in missing
    with pytest.raises(ValueError, match="not linked"):
        match_summary("web", "stranger", store=store, code=code)


def test_a_link_never_falls_back_to_package_names(tmp_path, monkeypatch, store):
    """Without a decision the Laravel back end stays unread, although its composer.json names the framework."""
    monkeypatch.setattr("infra.remote_consent.remote_source_allowed", lambda _project: False)
    code = linked_code(tmp_path, monkeypatch, web_calls=[], applications={"web": {"root": "", "role": "frontend", "requests_reader": "vue"}})
    store.link("web", "api")
    found = match_summary("web", "api", store=store, code=code)
    assert (found["available"], found["unread_project_id"]) == (False, "api") and "does not allow" in found["reason"]


def test_routes_the_model_found_are_marked(tmp_path, monkeypatch, store):
    monkeypatch.setattr("infra.remote_consent.remote_source_allowed", lambda _project: True)
    answers = iter([{"files": ["routes/api.php"]}, {"items": [{"method": "GET", "path": "/orders", "file": "routes/api.php", "line": line_of(LARAVEL["routes/api.php"], "'/orders'"), "name": "index"}]}])
    applications = {"api": {"root": "", "role": "backend", "framework": "Homemade"}, "web": {"root": "", "role": "frontend", "requests_reader": "vue"}}
    code = linked_code(tmp_path, monkeypatch, web_calls=[{"id": 0, "method": "GET", "url": "/orders"}], applications=applications)
    code.model_call = lambda _prompt, **_options: (json.dumps(next(answers)), "stand-in", "remote")
    store.link("web", "api")
    found = match_summary("web", "api", store=store, code=code)
    assert (found["available"], found["matched"], found["found_by_ai"]) == (True, 1, True)


def line_of(text, part):
    return next((number for number, line in enumerate(text.splitlines(), 1) if part in line), 0)
