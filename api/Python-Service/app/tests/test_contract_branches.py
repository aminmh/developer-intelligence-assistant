"""Branch-aware contract versions: @.archcore/frontend-assist/contract-change-notifications.spec.md (branch lanes)."""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api_contracts import events as change_events
from api_contracts.service import ContractService
from api_contracts.store import ContractStore

from tests.test_contract_change_events import OLD_ROUTES, breaking_change, contract, routes


class BranchRegistry:
    """Revisions newest first, each with the branch its commit was made on."""

    def __init__(self, rows: list[dict]):
        self.rows = rows

    def project_revisions(self, project_id):
        return [row for row in self.rows if row["project_id"] == project_id]

    def get_by_revision_id(self, project_id, revision_id):
        return next((row for row in self.rows if row["revision_id"] == revision_id), None)


def rev(revision_id: str, branch: str | None, project: str = "backend") -> dict:
    return {"project_id": project, "revision_id": revision_id, "state": "ready", "source_kind": "git",
            "commit": {"branch": branch} if branch else {}}


@pytest.fixture
def service(tmp_path, monkeypatch) -> ContractService:
    pushed: list = []
    monkeypatch.setattr(change_events, "publish_change", lambda event, projects, roles=None: pushed.append((event, set(projects))))
    svc = ContractService(ContractStore(tmp_path))
    svc.pushed = pushed  # type: ignore[attr-defined]
    return svc


def repo_source(service: ContractService) -> dict:
    source = service.store.create_source("backend", "repo_path", "Pets", {"path": "openapi.json"})
    service.store.attach(source["source_id"], "web", "consumer")
    return source


def ingest(service: ContractService, source: dict, document: dict, revision: dict) -> dict:
    source = service.store.get_source(source["source_id"])
    return service._ingest(source, json.dumps(document).encode(), revision_id=revision["revision_id"],
                           lane=service._source_lane(source, revision))


def test_the_first_branch_seen_becomes_the_tracked_branch(service):
    source = repo_source(service)
    assert ingest(service, source, contract(), rev("r1", "release.5.6"))["lane"] == ""
    assert service.store.get_source(source["source_id"])["config"]["branch"] == "release.5.6"
    assert ingest(service, source, contract(), rev("r2", None))["lane"] == ""          # unknown branch: tracked


def test_a_branch_change_never_moves_latest_and_is_listed_but_not_pushed(service):
    source = repo_source(service)
    ingest(service, source, contract(), rev("r1", "main"))
    tracked = service.store.newest_valid_version(source["source_id"])
    result = ingest(service, source, breaking_change(), rev("r2", "feature/pets"))
    assert result["outcome"] == "created" and result["lane"] == "feature/pets"
    assert service.store.newest_valid_version(source["source_id"])["version_id"] == tracked["version_id"]
    assert service.store.newest_valid_version(source["source_id"], lane="feature/pets")["lane"] == "feature/pets"
    assert service.pushed == []                                                          # a heads-up only
    listed = service.events_for_project("web")["events"]
    assert [(row["kind"], row["lane"], row["state"]) for row in listed] == [("contract", "feature/pets", "open")]
    assert listed[0]["max_severity"] == "breaking"          # judged against the tracked branch it would merge into

    # The same branch committing again compares with its own previous version, not with main.
    again = breaking_change()
    again["paths"]["/owners"] = {"get": {"responses": {"200": {"description": "ok"}}}}
    ingest(service, source, again, rev("r3", "feature/pets"))
    newest = service.events_for_project("web")["events"][0]
    assert newest["summary"] == {"breaking": 0, "risky": 0, "safe": 1}

    # Merged: main now carries the branch's contract, so the branch's events close and main's change is pushed.
    ingest(service, source, again, rev("r4", "main"))
    kinds = [(row["lane"], row["kind"]) for row in service.events_for_project("web")["events"]]
    assert kinds == [(None, "contract")]
    assert len(service.pushed) == 1 and service.pushed[0][1] == {"web"}


def test_a_branch_that_does_not_change_the_contract_creates_nothing(service):
    source = repo_source(service)
    ingest(service, source, contract(), rev("r1", "main"))
    assert ingest(service, source, contract(), rev("r2", "feature/ui"))["outcome"] == "unchanged"
    assert len(service.store.list_versions(source["source_id"])) == 1


def test_previous_revision_comes_from_the_same_branch(service):
    service._registry = BranchRegistry([
        rev("r5", "feature/x"), rev("r4", "main"), rev("r3", "feature/x"), rev("r2", "feature/y"), rev("r1", "main")])
    head = {"revision_id": "r5"}
    assert service._previous_ready("backend", head, lane="feature/x", tracked="main")["revision_id"] == "r3"
    assert service._previous_ready("backend", {"revision_id": "r4"}, tracked="main")["revision_id"] == "r1"
    assert service._previous_ready("backend", {"revision_id": "r2"}, lane="feature/y", tracked="main")["revision_id"] == "r1"
    assert service._previous_ready("backend", {"revision_id": "r4"})["revision_id"] == "r3"   # no tracked branch: any


def test_code_drift_on_another_branch_is_a_heads_up(service):
    source = service.store.create_source("backend", "upload", "Pets", {})
    service.ingest_upload(source["source_id"], json.dumps(contract()).encode())
    provider = service.store.attach(source["source_id"], "backend", "provider")
    service.store.set_attachment_branch(provider["attachment_id"], "main")
    service.store.attach(source["source_id"], "web", "consumer")
    service._registry = BranchRegistry([rev("r3", "feature/cleanup"), rev("r2", "main"), rev("r1", "main")])
    without_delete = routes(*[(r["method"], r["path"], r["action"]) for r in OLD_ROUTES["routes"] if r["method"] != "DELETE"])
    loaded = {"r2": OLD_ROUTES, "r3": without_delete}
    events = service.detect_code_drift("backend", rev("r3", "feature/cleanup"), routes_loader=lambda p, r: loaded[r])
    assert len(events) == 1 and events[0]["lane"] == "feature/cleanup" and events[0]["from_revision_id"] == "r2"
    assert service.pushed == []
    assert service.events_for_project("web")["events"][0]["headline"][0]["code"] == "route_removed_in_code"


def test_the_tracked_branch_can_be_changed_through_the_api(service, monkeypatch):
    from routers import api_contracts as routes_module

    secret = "s" * 32
    monkeypatch.setattr(routes_module.settings._env, "internal_secret", secret)
    monkeypatch.setattr(routes_module, "contract_service", service)
    app = FastAPI()
    app.include_router(routes_module.router)
    client = TestClient(app, headers={"X-Internal-Secret": secret})
    source = repo_source(service)
    base = f"/contracts/projects/backend/sources/{source['source_id']}/branch"
    answer = client.put(base, json={"branch": "release.6"})
    assert answer.status_code == 200 and answer.json()["config"]["branch"] == "release.6"
    assert client.put(base, json={"branch": "bad branch!"}).status_code == 400
    assert client.put(base, json={"branch": None}).status_code == 200
    assert "branch" not in service.store.get_source(source["source_id"])["config"]
    assert client.put(f"/contracts/projects/web/sources/{source['source_id']}/branch", json={"branch": "x"}).status_code == 404
    upload = service.store.create_source("backend", "upload", "Up", {})
    assert client.put(f"/contracts/projects/backend/sources/{upload['source_id']}/branch",
                      json={"branch": "main"}).status_code == 400


# ── contracts generated per commit (CI or the index hook) ──

class CommitRegistry(BranchRegistry):
    def get(self, project_id, commit_sha):
        return next((row for row in self.rows if row.get("commit_sha") == commit_sha),
                    {"project_id": project_id, "commit_sha": commit_sha, "state": "awaiting_source"})

    def archive_key(self, project_id, commit_sha):
        return f"{project_id}/{commit_sha}.zip"


def commit_rev(revision_id: str, sha: str, branch: str | None, state: str = "ready") -> dict:
    return {**rev(revision_id, branch), "commit_sha": sha, "source_ref": sha, "state": state}


def test_a_generated_contract_waits_for_its_commit_and_follows_its_branch(service):
    source = service.store.create_source("backend", "generated", "Pets", {})
    service.store.attach(source["source_id"], "web", "consumer")
    first, second, third = "a" * 40, "b" * 40, "c" * 40
    registry = CommitRegistry([commit_rev("r1", first, "main", state="awaiting_deployment")])
    service._registry = registry
    waiting = service.receive_generated("backend", "Pets", first, json.dumps(contract()).encode())
    assert waiting["state"] == "waiting_for_revision" and service.store.list_versions(source["source_id"]) == []

    registry.rows[0]["state"] = "ready"                        # the commit finished indexing
    assert service.on_revision_ready("backend", first) == 1
    version = service.store.newest_valid_version(source["source_id"])
    assert version["revision_id"] == "r1" and service.store.get_source(source["source_id"])["config"]["branch"] == "main"
    assert service.on_revision_ready("backend", first) == 0     # nothing uploaded twice

    registry.rows.insert(0, commit_rev("r2", second, "feature/x"))
    on_branch = service.receive_generated("backend", source["source_id"], second, json.dumps(breaking_change()).encode())
    assert on_branch["state"] == "ingested" and on_branch["lane"] == "feature/x"    # already indexed: at once
    assert service.store.newest_valid_version(source["source_id"])["version_id"] == version["version_id"]
    assert service.pushed == []

    registry.rows.insert(0, commit_rev("r3", third, "main"))
    service.receive_generated("backend", "Pets", third, json.dumps(breaking_change()).encode())
    assert len(service.pushed) == 1                              # the tracked branch changed: consumers hear it
    assert [row["lane"] for row in service.events_for_project("web")["events"]] == [None]   # the branch event closed


def test_generated_contract_input_is_checked(service):
    service.store.create_source("backend", "generated", "Pets", {})
    service._registry = CommitRegistry([])
    with pytest.raises(ValueError, match="commit SHA"):
        service.receive_generated("backend", "Pets", "abc", b"{}")
    with pytest.raises(ValueError, match="No single generated contract"):
        service.receive_generated("backend", "Orders", "a" * 40, b"{}")
    with pytest.raises(ValueError, match="10 MB"):
        service.receive_generated("backend", "Pets", "a" * 40, b"")
    with pytest.raises(ValueError):
        service.refresh(service.store.list_sources(project_id="backend")[0]["source_id"])


def test_the_upload_route_needs_the_project_token(service, monkeypatch):
    from routers import api_contracts as http

    calls = []
    monkeypatch.setattr(http, "contract_service",
                        type("S", (), {"receive_generated": staticmethod(lambda *a: calls.append(a) or {"state": "ok"})})())
    app = FastAPI()
    app.include_router(http.upload_router)
    client = TestClient(app)
    path = "/telemetry/projects/backend/snapshots/" + "a" * 40 + "/contracts/Pets"
    assert client.put(path, content=b"openapi: 3.0.0").status_code == 401
    monkeypatch.setattr(http, "check_request", lambda *_a: None)
    assert client.put(path, content=b"openapi: 3.0.0").json() == {"state": "ok"}
    assert calls == [("backend", "Pets", "a" * 40, b"openapi: 3.0.0")]


# ── the provider hears when its contract falls behind its code ──

def test_code_events_reach_the_provider_as_its_own_change(service, tmp_path):
    source = service.store.create_source("backend", "upload", "Pets", {})
    service.ingest_upload(source["source_id"], json.dumps(contract()).encode())
    service.store.attach(source["source_id"], "backend", "provider")
    service.store.attach(source["source_id"], "web", "consumer")
    service._registry = BranchRegistry([rev("r2", "main"), rev("r1", "main")])
    without_delete = routes(*[(r["method"], r["path"], r["action"]) for r in OLD_ROUTES["routes"] if r["method"] != "DELETE"])
    loaded = {"r1": OLD_ROUTES, "r2": without_delete}
    event = service.detect_code_drift("backend", rev("r2", "main"), routes_loader=lambda p, r: loaded[r])[0]
    assert len(service.pushed) == 1
    pushed_event, recipients = service.pushed[0]
    assert recipients == {"web", "backend"}
    provider_view = service.events_for_project("backend")["events"][0]
    consumer_view = service.events_for_project("web")["events"][0]
    assert provider_view["recipient_role"] == "provider" and consumer_view["recipient_role"] == "consumer"
    detail = service.event_detail(event["event_id"], "backend")
    assert detail["recipient_role"] == "provider" and detail["entries"][0]["calls"] == []

    old_root, new_root = tmp_path / "old", tmp_path / "new"
    for root, body in ((old_root, "return $pet;"), (new_root, "return new PetResource($pet);")):
        (root / "app").mkdir(parents=True)
        (root / "app/PetController.php").write_text(f"<?php {body}")
    roots = {"r1": {"root": str(old_root)}, "r2": {"root": str(new_root)}}
    seen = {}

    def reviewer(project, prompt):
        seen.update(prompt)
        return {"patch_yaml": "paths:\n  /pets/{id}:\n    delete: null\n", "explanation": "DELETE was removed from the code."}

    patch = service.propose_contract_patch(event["event_id"], "backend", routes_loader=lambda p, r: roots[r],
                                           reviewer=reviewer)
    assert patch["operations"] == ["DELETE /pets/{id}"] and patch["patch_yaml"].startswith("paths:")
    assert "+<?php return new PetResource($pet);" in seen["changes"][0]["diff"]
    assert seen["operations"][0]["operation"] == "DELETE /pets/{id}"
    with pytest.raises(ValueError, match="provider"):
        service.propose_contract_patch(event["event_id"], "web", routes_loader=lambda p, r: roots[r], reviewer=reviewer)


def test_the_contract_patch_route_reports_refused_sharing(service, monkeypatch):
    from infra.remote_consent import RemoteSourceNotAllowed
    from routers import api_contracts as routes_module

    secret = "s" * 32
    monkeypatch.setattr(routes_module.settings._env, "internal_secret", secret)
    monkeypatch.setattr(routes_module, "contract_service", service)
    monkeypatch.setattr(service, "event_for_project", lambda *_a: {"event_id": "ce_x"})

    def refuse(*_a, **_k):
        raise RemoteSourceNotAllowed("backend")

    monkeypatch.setattr(service, "propose_contract_patch", refuse)
    app = FastAPI()
    app.include_router(routes_module.router)
    client = TestClient(app, headers={"X-Internal-Secret": secret})
    answer = client.post("/contracts/projects/backend/events/ce_" + "a" * 32 + "/contract-patch")
    assert answer.status_code == 403 and "turned off" in answer.json()["detail"]


def test_event_detail_says_which_commit_the_call_sites_come_from(service):
    source = service.store.create_source("backend", "upload", "Pets", {})
    service.store.attach(source["source_id"], "web", "consumer")
    service.ingest_upload(source["source_id"], json.dumps(contract()).encode())
    service.ingest_upload(source["source_id"], json.dumps(breaking_change()).encode())
    event = service.events_for_project("web")["events"][0]
    service._registry = BranchRegistry([{**rev("rev_web", "develop", project="web"), "commit_sha": "d" * 40,
                                         "updated_at": "2026-11-30 08:00:00"}])
    ui_map = {"revision_id": "rev_web", "notes": [], "components": [], "routes": [], "http_calls": []}
    detail = service.event_detail(event["event_id"], "web", ui_map_loader=lambda *_a: ui_map)
    assert detail["call_sites_from"] == {"revision_id": "rev_web", "commit_sha": "d" * 40, "branch": "develop",
                                         "indexed_at": "2026-11-30 08:00:00"}
