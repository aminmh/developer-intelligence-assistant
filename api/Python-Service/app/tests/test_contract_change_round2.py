"""Change notifications, round 2: origin, usage events for providers, and drafts.

Spec: @.archcore/frontend-assist/contract-change-notifications.spec.md.
"""

from __future__ import annotations

import base64
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api_contracts import events as change_events
from api_contracts.code_drift import handlers_by_operation
from api_contracts.model import load_contract
from api_contracts.service import ContractService
from api_contracts.store import ContractStore
from api_contracts.usage_drift import usage_items
from telemetry.commit_meta import FORMAT, clean, decode_header, parse_log
from telemetry.registry import SnapshotRegistry
from telemetry.snapshot import Snapshot

from tests.test_contract_change_events import OLD_ROUTES, breaking_change, contract, model, upload


# ── commit metadata ─────────────────────────────────────────────────────────

def test_git_log_output_is_parsed_and_cleaned():
    assert FORMAT.count("%x1f") == 5  # the sixth field holds the Co-authored-by trailers
    raw = "Amin\x1famin@example.test\x1fAmin\x1f2026-11-29T14:30:00+03:30\x1fDrop  tag\nfrom Pet\n"
    meta = parse_log(raw.encode(), "release.5.6.0")
    assert meta == {"author": "Amin", "author_email": "amin@example.test", "committer": "Amin",
                    "committed_at": "2026-11-29T14:30:00+03:30", "subject": "Drop tag from Pet", "branch": "release.5.6.0"}
    assert parse_log("too\x1ffew") is None
    assert clean({"author": "x" * 500, "committed_at": "yesterday", "author_email": "nope", "extra": "dropped"}) == \
        {"author": "x" * 200}
    assert clean({"author": "  "}) is None


def test_commit_header_is_validated_and_bad_input_ignored():
    good = base64.b64encode(json.dumps({"author": "Amin", "branch": "main", "token": "secret"}).encode()).decode()
    assert decode_header(good) == {"author": "Amin", "branch": "main"}
    assert decode_header("not base64!!") is None
    assert decode_header(base64.b64encode(b"[1, 2]").decode()) is None
    assert decode_header("A" * 5000) is None
    assert decode_header(None) is None


def test_registry_keeps_commit_metadata_and_adds_it_to_an_earlier_registration(tmp_path: Path):
    registry = SnapshotRegistry(tmp_path / "registry")
    snapshot = Snapshot("backend", "a" * 40, "b" * 64)
    registry.register(snapshot)
    assert "commit" not in registry.get("backend", "a" * 40)
    registry.register(snapshot, commit={"author": "Amin", "branch": "main"})
    registry.register(snapshot, commit={"author": "Someone else"})            # the first metadata stays
    row = registry.get("backend", "a" * 40)
    assert row["commit"] == {"author": "Amin", "branch": "main"}
    assert registry.get_by_revision_id("backend", row["revision_id"])["commit"]["author"] == "Amin"


def test_upload_route_reads_the_commit_header_and_index_now(tmp_path: Path, monkeypatch):
    from telemetry import http

    calls = []

    class Recorder:
        def __init__(self, *_args):
            pass

        def upload(self, project_id, commit_sha, data, *, commit=None, index_now=False):
            calls.append((project_id, commit_sha, commit, index_now))
            return {"state": "indexing"}

    monkeypatch.setattr(http, "SourceService", Recorder)
    monkeypatch.setattr(http, "check_request", lambda *_a: None)
    monkeypatch.setattr(http, "get_registry", lambda: None)
    monkeypatch.setattr(http, "get_storage", lambda: None)
    app = FastAPI()
    app.include_router(http.router)
    client = TestClient(app)
    meta = base64.b64encode(json.dumps({"author": "Amin", "subject": "s" * 300}).encode()).decode()
    path = "/telemetry/projects/backend/snapshots/" + "a" * 40 + "/source"
    headers = {"Content-Type": "application/zip"}
    assert client.put(path + "?index=now", content=b"zip", headers={**headers, "X-Commit-Meta": meta}).status_code == 200
    assert client.put(path, content=b"zip", headers={**headers, "X-Commit-Meta": "garbage"}).status_code == 200
    assert calls[0] == ("backend", "a" * 40, {"author": "Amin", "subject": "s" * 200}, True)
    assert calls[1][2:] == (None, False)


# ── origin on events, and the store migration ───────────────────────────────

class OriginRegistry:
    def __init__(self, revisions: list[dict]):
        self.revisions = revisions

    def project_revisions(self, project_id):
        return [row for row in self.revisions if row["project_id"] == project_id]

    def get_by_revision_id(self, project_id, revision_id):
        return next((row for row in self.revisions if row["project_id"] == project_id
                     and row["revision_id"] == revision_id), None)


@pytest.fixture
def service(tmp_path) -> ContractService:
    return ContractService(ContractStore(tmp_path))


def test_event_origin_comes_from_the_revision_commit_and_email_stays_out_of_pushes(service, monkeypatch):
    pushed = []
    monkeypatch.setattr(change_events, "publish_change", lambda event, projects, roles=None: pushed.append(event))
    service._registry = OriginRegistry([{"project_id": "backend", "revision_id": "rev_2", "commit_sha": "c" * 40,
                                         "updated_at": "2026-11-29 11:00:00",
                                         "commit": {"author": "Amin", "author_email": "amin@example.test",
                                                    "branch": "release.5.6.0"}}])
    source = service.store.create_source("backend", "upload", "Pets", {})
    service.store.attach(source["source_id"], "web", "consumer")
    upload(service, source["source_id"], contract())
    version = service._ingest(source, json.dumps(breaking_change()).encode(), revision_id="rev_2")
    event = service.store.get_event(service.store.list_events([source["source_id"]])[0]["event_id"])
    assert version["outcome"] == "created"
    assert event["origin"]["author"] == "Amin" and event["origin"]["commit_sha"] == "c" * 40
    assert event["origin"]["branch"] == "release.5.6.0" and event["origin"]["revision_id"] == "rev_2"
    listed = service.events_for_project("web")["events"][0]
    assert listed["origin"]["author"] == "Amin" and "author_email" not in listed["origin"]
    assert listed["recipient_project_id"] == "web" and listed["consumer_project_id"] == "web"


def test_an_older_events_table_gains_the_new_columns(tmp_path: Path):
    db = sqlite3.connect(tmp_path / "contracts.sqlite")
    db.execute("""CREATE TABLE contract_change_events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE, source_id TEXT NOT NULL,
        provider_project_id TEXT NOT NULL, kind TEXT NOT NULL, from_version_id TEXT, to_version_id TEXT,
        from_revision_id TEXT, to_revision_id TEXT, max_severity TEXT, summary TEXT NOT NULL,
        items TEXT NOT NULL, created_at TEXT NOT NULL)""")
    db.execute("""INSERT INTO contract_change_events(event_id, source_id, provider_project_id, kind, summary, items,
                  created_at) VALUES ('ce_old', 'cs_1', 'backend', 'contract', '{}', '[]', '2026-11-01T00:00:00+00:00')""")
    db.commit()
    db.close()
    store = ContractStore(tmp_path)
    old = store.get_event("ce_old")
    assert old["origin"] is None and old["state"] is None and old["consumer_project_id"] is None
    assert [row["event_id"] for row in store.list_events(["cs_1"])] == ["ce_old"]


# ── usage events: the front end moved, the back end hears ───────────────────

def ui_map(*calls: dict, models: list | None = None) -> dict:
    return {"revision_id": "rev", "notes": [], "models": models or [],
            "http_calls": [{"id": index, "query": [], "query_complete": True, "has_body": False, "body_keys": None,
                            "body_complete": False, "symbol": "", **call} for index, call in enumerate(calls)]}


LIST = {"method": "GET", "url": "/api/pets", "file": "src/pets.ts", "line": 3, "symbol": "list"}
SHOW = {"method": "GET", "url": "/api/pets/${id}", "file": "src/pets.ts", "line": 9, "symbol": "show"}


def test_usage_items_report_new_expectations_and_dependencies_but_not_moves():
    contract_model = model(contract())
    old = ui_map(LIST, SHOW)
    moved = ui_map({**LIST, "line": 30}, {**SHOW, "line": 90})
    assert usage_items(old, moved, contract_model, "web") == []

    new = ui_map({**LIST, "query": ["limit", "colour"]},
                 {"method": "GET", "url": "/api/vets", "file": "src/vets.ts", "line": 4, "symbol": "vets"},
                 {"method": "POST", "url": "/api/pets", "file": "src/pets.ts", "line": 20, "symbol": "create",
                  "has_body": True, "body_keys": ["name", "nickname"]})
    found = {(item["severity"], item["code"], item["operation"], item["pointer"]) for item in
             usage_items(old, new, contract_model, "web")}
    assert ("risky", "unknown_query_parameter", "GET /pets", "colour") in found
    assert ("risky", "unknown_operation", None, None) in found
    assert ("risky", "unknown_body_property", "POST /pets", "nickname") in found
    assert ("safe", "operation_now_used", "POST /pets", None) in found
    assert ("safe", "operation_no_longer_used", "GET /pets/{id}", None) in found
    unknown = next(item for item in usage_items(old, new, contract_model, "web") if item["code"] == "unknown_operation")
    assert unknown["location"] == {"file": "src/vets.ts", "line": 4, "symbol": "vets"}
    assert "web calls an endpoint the contract does not define: GET /api/vets" == unknown["message"]


def test_usage_event_reaches_providers_only(service, monkeypatch):
    pushed = []
    monkeypatch.setattr(change_events, "publish_change", lambda event, projects, roles=None: pushed.append(set(projects)))
    source = service.store.create_source("backend", "upload", "Pets", {})
    upload(service, source["source_id"], contract())
    service.store.attach(source["source_id"], "gateway-api", "provider")
    service.store.attach(source["source_id"], "web", "consumer")
    service.store.attach(source["source_id"], "admin", "consumer")
    service._registry = OriginRegistry([
        {"project_id": "web", "revision_id": "rev_2", "state": "ready", "source_kind": "git",
         "commit": {"author": "Sara", "branch": "feature/vets"}},
        {"project_id": "web", "revision_id": "rev_1", "state": "ready", "source_kind": "git"},
    ])
    maps = {"rev_1": ui_map(LIST),
            "rev_2": ui_map(LIST, {"method": "GET", "url": "/api/vets", "file": "src/vets.ts", "line": 4})}
    events = service.detect_usage_drift("web", {"revision_id": "rev_2"},
                                        ui_map_loader=lambda project, revision: maps[revision])
    assert len(events) == 1 and events[0]["kind"] == "usage" and events[0]["consumer_project_id"] == "web"
    assert events[0]["origin"]["author"] == "Sara" and events[0]["origin"]["project_id"] == "web"
    assert pushed == [{"backend", "gateway-api"}]
    assert service.events_for_project("web")["events"] == []            # a consumer never sees its own usage
    assert service.events_for_project("admin")["events"] == []
    listed = service.events_for_project("backend")["events"]
    assert [row["kind"] for row in listed] == ["usage"]
    assert listed[0]["consumer_project_id"] == "web" and listed[0]["recipient_project_id"] == "backend"

    routes = {"framework": "laravel", "root": None, "routes": OLD_ROUTES["routes"]}
    service._registry.latest_ready = lambda project, kinds: {"revision_id": "rev_backend"}
    detail = service._usage_detail(service.store.get_event(listed[0]["event_id"]), "backend",
                                   routes_loader=lambda *_a: routes)
    assert detail["consumer_project_id"] == "web"
    entry = next(e for e in detail["entries"] if e["items"][0]["code"] == "unknown_operation")
    assert entry["calls"][0]["file"] == "src/vets.ts" and entry["calls"][0]["project_id"] == "web"
    assert detail["notes"] == []
    with pytest.raises(LookupError):
        service.event_for_project(listed[0]["event_id"], "web")


def test_handlers_are_found_for_contract_operations():
    found = handlers_by_operation({"framework": "laravel", "routes": OLD_ROUTES["routes"]}, model(contract()))
    assert found["GET /pets/{id}"] == {"file": "app/Http/Controllers/PetShowController.php", "line": None}
    assert found["DELETE /pets/{id}"]["file"] == "app/Http/Controllers/PetController.php"


def test_a_project_that_is_not_a_front_end_produces_no_usage_event(service):
    source = service.store.create_source("backend", "upload", "Pets", {})
    upload(service, source["source_id"], contract())
    service.store.attach(source["source_id"], "worker", "consumer")
    service._registry = OriginRegistry([
        {"project_id": "worker", "revision_id": "rev_2", "state": "ready", "source_kind": "git"},
        {"project_id": "worker", "revision_id": "rev_1", "state": "ready", "source_kind": "git"}])

    def unavailable(*_a):
        raise RuntimeError("no front end")

    assert service.detect_usage_drift("worker", {"revision_id": "rev_2"}, ui_map_loader=unavailable) == []


# ── drafts: author first, then share ────────────────────────────────────────

def test_draft_preview_judges_without_storing_and_finds_consumer_calls(service):
    source = service.store.create_source("backend", "upload", "Pets", {})
    upload(service, source["source_id"], contract())
    service.store.attach(source["source_id"], "web", "consumer")
    preview = service.preview_draft(source["source_id"], json.dumps(breaking_change()).encode(),
                                    ui_map_loader=lambda *_a: ui_map(LIST, SHOW))
    assert preview["max_severity"] == "breaking" and not preview["unchanged"]
    web = preview["consumers"][0]
    assert web["project_id"] == "web" and web["call_count"] == 2
    assert {call["operation"] for call in web["calls"]} == {"GET /pets", "GET /pets/{id}"}
    assert len(service.store.list_versions(source["source_id"])) == 1
    assert service.store.list_events([source["source_id"]]) == []
    same = service.preview_draft(source["source_id"], json.dumps(contract()).encode(), ui_map_loader=lambda *_a: {})
    assert same["items"] == [] and same["unchanged"]
    with pytest.raises(ValueError):
        service.preview_draft(source["source_id"], b"{not a contract")


def test_shared_drafts_replace_each_other_and_close_on_a_committed_version(service, monkeypatch):
    pushed = []
    monkeypatch.setattr(change_events, "publish_change", lambda event, projects, roles=None: pushed.append((event["kind"], set(projects))))
    source = service.store.create_source("backend", "upload", "Pets", {})
    upload(service, source["source_id"], contract())
    service.store.attach(source["source_id"], "web", "consumer")
    amin = {"id": "u-amin", "name": "Amin"}
    first = service.share_draft(source["source_id"], json.dumps(breaking_change()).encode(), amin,
                                branch="feature/pets", base_commit="d" * 40)["event"]
    assert first["kind"] == "draft" and first["state"] == "open" and first["origin"]["author"] == "Amin"
    assert pushed == [("draft", {"web"})]
    second_doc = breaking_change()
    del second_doc["paths"]["/pets/{id}"]["delete"]
    second = service.share_draft(source["source_id"], json.dumps(second_doc).encode(), amin)["event"]
    other = service.share_draft(source["source_id"], json.dumps(breaking_change()).encode(), {"id": "u-sara"})["event"]
    listed = [row["event_id"] for row in service.events_for_project("web")["events"]]
    assert listed == [other["event_id"], second["event_id"]]          # the first draft was replaced
    assert service.store.get_event(first["event_id"])["state"] == "superseded"

    detail = service.event_detail(second["event_id"], "web", ui_map_loader=lambda *_a: ui_map(SHOW))
    assert any(entry["calls"] for entry in detail["entries"])

    upload(service, source["source_id"], second_doc)                   # committed: every open draft closes
    kinds = [row["kind"] for row in service.events_for_project("web")["events"]]
    assert kinds == ["contract"]
    assert service.store.get_event(other["event_id"])["state"] == "closed"
    with pytest.raises(ValueError):
        service.share_draft(source["source_id"], json.dumps(second_doc).encode(), amin)   # nothing changes


def test_drafts_expire_after_their_lifetime(service):
    source = service.store.create_source("backend", "upload", "Pets", {})
    upload(service, source["source_id"], contract())
    service.store.attach(source["source_id"], "web", "consumer")
    event = service.share_draft(source["source_id"], json.dumps(breaking_change()).encode(), {"id": "u-1"})["event"]
    old = (datetime.now(timezone.utc) - timedelta(hours=73)).isoformat(timespec="seconds")
    with service.store._connect() as db:
        db.execute("UPDATE contract_change_events SET created_at=? WHERE event_id=?", (old, event["event_id"]))
    assert service.events_for_project("web")["events"] == []


def test_draft_routes_only_serve_the_contracts_providers(service, monkeypatch):
    from routers import api_contracts as routes_module

    secret = "s" * 32
    monkeypatch.setattr(routes_module.settings._env, "internal_secret", secret)
    monkeypatch.setattr(routes_module, "contract_service", service)
    monkeypatch.setattr(change_events, "publish_change", lambda *_a: 0)
    app = FastAPI()
    app.include_router(routes_module.router)
    client = TestClient(app, headers={"X-Internal-Secret": secret})
    source = service.store.create_source("backend", "upload", "Pets", {})
    upload(service, source["source_id"], contract())
    service.store.attach(source["source_id"], "web", "consumer")
    body = {"content": json.dumps(breaking_change()), "author": {"id": "u-1", "name": "Amin"}, "branch": "main"}
    base = f"/contracts/projects/{{}}/sources/{source['source_id']}/drafts"
    assert client.post(base.format("web") + "/preview", json=body).status_code == 404     # a consumer
    preview = client.post(base.format("backend") + "/preview", json=body)
    assert preview.status_code == 200 and preview.json()["max_severity"] == "breaking"
    assert client.post(base.format("backend"), json={**body, "author": {}}).status_code == 400
    assert client.post(base.format("backend"), json={"author": {"id": "u-1"}}).status_code == 400
    shared = client.post(base.format("backend"), json=body)
    assert shared.status_code == 200 and shared.json()["event"]["kind"] == "draft"
    event_id = shared.json()["event"]["event_id"]
    assert client.get(f"/contracts/projects/web/events/{event_id}").status_code == 200
    assert client.get(f"/contracts/projects/backend/events/{event_id}").status_code == 404


def test_git_sync_records_commit_branch_and_pusher(tmp_path: Path):
    from telemetry.git_source import GitSourceService
    from telemetry.source import SourceService
    from tests.test_git_source import MemoryStorage, archive

    registry = SnapshotRegistry(tmp_path / "registry")
    sources = SourceService(registry, MemoryStorage(), indexer=lambda *_a, **_k: {})
    meta = {"author": "Amin", "committed_at": "2026-11-29T10:00:00Z", "subject": "Drop tag"}
    git = GitSourceService(registry, sources, lambda *_a: ("e" * 40, archive(), None, meta))
    git.configure("user-1", "backend", "git@gitlab.example.com:team/api.git", "release.5.6.0")
    git.synchronize("user-1", "backend", pushed_by="Sara")
    assert registry.get("backend", "e" * 40)["commit"] == {**meta, "branch": "release.5.6.0", "pushed_by": "Sara"}


# ── code drift through the symbol graph, reviewed by AI (any language or framework) ──

def _trees(tmp_path: Path) -> tuple[Path, Path]:
    old, new = tmp_path / "old", tmp_path / "new"
    for root, body in ((old, "    #[Groups(['pet:list'])]\n    private int $id;\n"), (new, "    private int $id;\n")):
        (root / "src/Entity").mkdir(parents=True)
        (root / "src/Entity/Pet.php").write_text(f"<?php\nclass Pet\n{{\n{body}}}\n")
    return old, new


IMPACT = {"changed": [{"fqn": "App\\Entity\\Pet", "path": "src/Entity/Pet.php", "line": 2}],
          "impacted": [{"fqn": "App\\Controller\\PetController::index", "via": [
              "App\\Controller\\PetController::index", "App\\Entity\\Pet"]}],
          "routes": [{"source": "static", "method": "GET", "path": "/api/pets", "fqn": "App\\Controller\\PetController::index", "depth": 1},
                     {"source": "static", "method": "DELETE", "path": "/api/pets/{id}", "fqn": "App\\Controller\\PetController::delete", "depth": 2},
                     {"source": "static", "method": "GET", "path": "/api/unknown", "fqn": "X::y", "depth": 1}]}


def inferred_items(*revisions, impact, reviewer) -> list[dict]:
    from api_contracts.ai_drift import find_candidates, review

    return review(find_candidates(*revisions, impact=impact), reviewer)


def test_ai_review_judges_operations_reached_through_the_graph_and_never_marks_errors(tmp_path):
    old, new = _trees(tmp_path)
    seen = {}

    def reviewer(project_id, prompt):
        seen.update(prompt)
        return {"operations": [
            {"operation": "GET /pets", "affects": "response", "severity": "breaking", "fields": ["data[].id"],
             "explanation": "Pet.id is no longer serialized, so list items lose id.", "confidence": 0.9},
            {"operation": "DELETE /pets/{id}", "affects": "none", "severity": "safe", "fields": [],
             "explanation": "Unrelated.", "confidence": 0.8}]}

    items = inferred_items("backend", "rev_1", "rev_2", model(contract()), old, new,
                           impact=lambda *_a: IMPACT, reviewer=reviewer)
    assert [(i["severity"], i["code"], i["operation"]) for i in items] == [("risky", "ai_inferred_change", "GET /pets")]
    assert items[0]["ai_severity"] == "breaking" and items[0]["confidence"] == 0.9 and items[0]["inferred"] is True
    assert items[0]["pointer"] == "data[].id" and "no longer serialized" in items[0]["message"]
    assert [row["operation"] for row in seen["operations"]] == ["GET /pets", "DELETE /pets/{id}"]   # nearest first
    assert seen["operations"][0]["call_path"][-1] == "App\\Entity\\Pet"
    assert "-    #[Groups(['pet:list'])]" in seen["changes"][0]["diff"]
    assert '"responses"' in seen["operations"][0]["contract"]


def test_without_the_model_the_change_is_still_reported(tmp_path):
    from api_contracts import ai_drift
    from infra.remote_consent import RemoteSourceNotAllowed

    old, new = _trees(tmp_path)

    def refused(project_id, prompt):
        raise RemoteSourceNotAllowed(project_id)

    items = inferred_items("backend", "rev_1", "rev_2", model(contract()), old, new,
                           impact=lambda *_a: IMPACT, reviewer=refused)
    assert {(i["severity"], i["code"], i["operation"]) for i in items} == {
        ("risky", "code_behind_operation_changed", "GET /pets"),
        ("risky", "code_behind_operation_changed", "DELETE /pets/{id}")}
    assert "turned off for this project" in items[0]["message"]
    assert "PetController::index → App\\Entity\\Pet" in items[0]["message"]

    budget = ai_drift.MAX_REVIEWED_OPERATIONS
    try:
        ai_drift.MAX_REVIEWED_OPERATIONS = 1
        items = inferred_items("backend", "rev_1", "rev_2", model(contract()), old, new,
                               impact=lambda *_a: IMPACT, reviewer=lambda *_a: {"operations": []})
    finally:
        ai_drift.MAX_REVIEWED_OPERATIONS = budget
    messages = {i["operation"]: i["message"] for i in items}
    assert "more than 1 operations" in messages["DELETE /pets/{id}"]
    assert "did not cover it" in messages["GET /pets"]


def test_ai_items_replace_the_handler_signal_and_wait_for_an_unchanged_contract(service, monkeypatch, tmp_path):
    from api_contracts import service as service_module
    from api_contracts.ai_drift import Candidates

    monkeypatch.setattr(change_events, "publish_change", lambda *_a: 0)
    source = service.store.create_source("backend", "upload", "Pets", {})
    upload(service, source["source_id"], contract())
    service.store.attach(source["source_id"], "backend", "provider")
    service._registry = OriginRegistry([
        {"project_id": "backend", "revision_id": "rev_2", "state": "ready", "source_kind": "git"},
        {"project_id": "backend", "revision_id": "rev_1", "state": "ready", "source_kind": "git"}])
    old_root, new_root = tmp_path / "o", tmp_path / "n"
    for root, body in ((old_root, "a"), (new_root, "b")):
        (root / "app/Http/Controllers").mkdir(parents=True)
        (root / "routes").mkdir()
        (root / "routes/api.php").write_text("<?php")
        (root / "app/Http/Controllers/PetController.php").write_text(body)
        (root / "app/Http/Controllers/PetShowController.php").write_text(body)
    docs = {"rev_1": {**OLD_ROUTES, "root": str(old_root)}, "rev_2": {**OLD_ROUTES, "root": str(new_root)}}
    calls = []

    def candidates(project_id, previous, current, contract_model, old, new, *, routes):
        calls.append((previous, current, old.name, new.name))
        return Candidates(project_id, settled=[
            {"severity": "risky", "code": "ai_inferred_change", "operation": "GET /pets", "pointer": "id",
             "location": {"file": None, "line": None}, "message": "AI review (response): id removed."}])

    monkeypatch.setattr(service_module, "find_candidates", candidates)
    events = service.detect_code_drift("backend", {"revision_id": "rev_2"},
                                       routes_loader=lambda project, revision: docs[revision])
    assert calls == [("rev_1", "rev_2", "o", "n")]
    codes_seen = {(i["code"], i["operation"]) for i in events[0]["items"]}
    assert ("ai_inferred_change", "GET /pets") in codes_seen
    assert ("handler_changed_contract_unchanged", "GET /pets") not in codes_seen      # replaced by the review
    assert ("handler_changed_contract_unchanged", "GET /pets/{id}") in codes_seen     # not reviewed: kept


def test_the_reviewer_retries_transient_model_failures_but_not_refused_sharing(monkeypatch):
    from api_contracts.ai_drift import Reviewer
    from infra.remote_consent import RemoteSourceNotAllowed
    from runtime import llm

    monkeypatch.setattr(llm, "remote_configured", lambda: True)
    import infra.remote_consent as consent
    monkeypatch.setattr(consent, "require_remote_source_allowed", lambda project: None)
    answers = iter([RuntimeError("429"), ('{"operations": []}', "m", "remote")])

    def flaky(*_a, **_k):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer

    slept = []
    assert Reviewer(flaky, sleep=slept.append)("backend", {}) == {"operations": []}
    assert slept == [3.0]

    def refuse(project):
        raise RemoteSourceNotAllowed(project)

    monkeypatch.setattr(consent, "require_remote_source_allowed", refuse)
    with pytest.raises(RemoteSourceNotAllowed):
        Reviewer(lambda *_a, **_k: ('{}', "m", "remote"), sleep=slept.append)("backend", {})
    assert slept == [3.0]


def test_the_reviewer_asks_only_while_an_answer_is_still_useful(monkeypatch):
    from api_contracts.ai_drift import Reviewer
    from runtime import llm

    monkeypatch.setattr(llm, "remote_configured", lambda: False)
    asked, slept = [], []

    def failing(*_a, timeout, **_k):
        asked.append(timeout)
        raise RuntimeError("busy")

    with pytest.raises(RuntimeError):                    # 40 s left: no waiting past them
        Reviewer(failing, sleep=slept.append, time_left=iter([40.0, 40.0, 5.0, 5.0]).__next__)("backend", {})
    assert asked == [40.0, 5.0] and slept == [3.0]
    with pytest.raises(TimeoutError):
        Reviewer(failing, time_left=lambda: 0.0)("backend", {})
    assert len(asked) == 2
