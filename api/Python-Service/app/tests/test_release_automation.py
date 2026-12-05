"""Release gate automation: checks on indexing, deploy-following baselines, links and the status queue.

Contract: .archcore/release/release-gate-automation.spec.md
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest

from regression.model import new_report
from release.store import ReleaseStore

SECRET = "s" * 40
INTERNAL = {"x-internal-secret": SECRET}
SHA_BASE, SHA_CANDIDATE, SHA_OTHER, SHA_UNKNOWN = "a" * 40, "b" * 40, "c" * 40, "d" * 40
REV = {SHA_BASE: "rev_" + "1" * 32, SHA_CANDIDATE: "rev_" + "2" * 32, SHA_OTHER: "rev_" + "3" * 32}
SOURCE = {"project_id": "pizza", "user_id": "u1", "repository": "acme/pizza", "remote_url": None,
          "credential_id": "cred_1", "branch": "main"}


class Registry:
    """Ready revisions, running containers per environment, and the project's Git sources."""

    def __init__(self, running=(("production", SHA_BASE),), sources=(SOURCE,)):
        self.running, self.sources = list(running), list(sources)

    def get(self, project_id, commit_sha):
        if commit_sha in REV:
            return {"commit_sha": commit_sha, "revision_id": REV[commit_sha], "state": "ready"}
        return {"commit_sha": commit_sha, "state": "awaiting_source"}

    def running_deployments(self, project_id, commit_sha=None):
        return [{"project_id": project_id, "environment": env, "commit_sha": sha, "service": "web"}
                for env, sha in self.running]

    def list_git_sources(self):
        return self.sources

    def git_source_for_repository(self, repository):
        return next((s for s in self.sources if s["repository"] == repository), None)


@pytest.fixture
def stores(tmp_path):
    from regression.store import RegressionStore

    return ReleaseStore(tmp_path / "release.sqlite"), RegressionStore(tmp_path / "regression.sqlite")


def _starter(started):
    def start(project_id, base, candidate, *, created_by=None, store=None):
        started.append((base, candidate))
        return store.create(project_id, base, candidate, created_by)
    return start


def test_on_index_checks_monitor_seen_environments_of_git_sourced_projects(stores):
    from release.auto import on_revision_ready

    releases, checks = stores
    started: list = []

    def ready(registry, sha=SHA_CANDIDATE):
        return on_revision_ready("pizza", sha, store=releases, registry=registry, checks=checks,
                                 starter=_starter(started))

    # Clause 1: no Git source and nothing recorded -> nothing starts and nothing is queued.
    assert ready(Registry(sources=())) == [] and started == [] and releases.pending_statuses() == []

    # Clause 2: a Git source adds environments running exactly one commit; two commits are ambiguous.
    registry = Registry(running=[("production", SHA_BASE), ("staging", SHA_BASE), ("staging", SHA_OTHER)])
    results = ready(registry)
    assert {r["environment"]: r["status"] for r in results} == {"production": "started"}
    assert started == [(REV[SHA_BASE], REV[SHA_CANDIDATE])]

    # Clause 3: one queued status per environment whose check started or exists; queuing is idempotent.
    ready(registry)
    queued = releases.pending_statuses()
    assert [(q["environment"], q["commit_sha"]) for q in queued] == [("production", SHA_CANDIDATE)]
    assert len(started) == 1

    # The baseline commit itself is not compared and gets no status.
    assert {r["status"] for r in ready(registry, SHA_BASE)} == {"same_commit"}
    assert len(releases.pending_statuses()) == 1


def test_monitor_follows_a_single_running_commit(stores):
    from release.auto import MONITOR, on_deployments_reported

    releases, _ = stores
    releases.record_baseline("pizza", "production", SHA_BASE, user="op")
    releases.record_baseline("pizza", "staging", SHA_BASE, user="op")

    # Clause 4: the recorded baseline follows the one commit the monitor now sees running.
    registry = Registry(running=[("production", SHA_CANDIDATE), ("staging", SHA_CANDIDATE), ("staging", SHA_OTHER)])
    updated = on_deployments_reported("pizza", store=releases, registry=registry)
    assert [(u["environment"], u["commit_sha"], u["user"]) for u in updated] == [("production", SHA_CANDIDATE, MONITOR)]
    # F1: several commits in one environment leave its baseline unchanged.
    assert releases.baseline("pizza", "staging")["commit_sha"] == SHA_BASE
    # Unchanged deploys record nothing; environments without a recorded baseline are not created.
    assert on_deployments_reported("pizza", store=releases, registry=Registry(running=[("production", SHA_CANDIDATE),
                                                                                      ("qa", SHA_OTHER)])) == []
    assert releases.baseline("pizza", "qa") is None


def test_monitor_hook_never_raises(monkeypatch):
    from release import auto

    def boom(project_id):
        raise RuntimeError("down")

    monkeypatch.setattr(auto, "on_deployments_reported", boom)
    auto.record_deployed_quietly("pizza")


@pytest.fixture
def client(stores, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from release import http

    releases, checks = stores
    registry = Registry()
    started: list = []
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    monkeypatch.setattr(http, "_registry", lambda: registry)
    monkeypatch.setattr(http, "_regression_store", lambda: checks)
    monkeypatch.setattr(http, "_release_store", lambda: releases)
    monkeypatch.setattr(http, "start_static", _starter(started))
    app = FastAPI()
    app.include_router(http.router)
    return TestClient(app), releases, checks, registry


def _finish(checks, contract_changes):
    check = checks.create("pizza", REV[SHA_BASE], REV[SHA_CANDIDATE], "u1")
    report = new_report(check["check_id"], "pizza", REV[SHA_BASE], REV[SHA_CANDIDATE])
    report.update(tier="replay", contract_changes=contract_changes,
                  sentry={"available": True, "window_days": 14, "symbols_with_errors": 0},
                  static_rule_changes={"state": "done", "blocking": 0, "introduced": []})
    checks.save("pizza", check["check_id"], state="done", report=report)
    return check


RISKY = {"severity": "risky", "code": "response_property_nullable", "operation": "GET /orders/{id}",
         "pointer": "/responses/200/total", "message": "total may be null.", "source_id": "src_1"}


def test_links_to_the_panel_and_each_finding_that_needs_acceptance(client):
    from release.http import read_gate

    _, _, checks, _ = client
    _finish(checks, [RISKY])
    gate = read_gate("pizza", SHA_CANDIDATE, "production", user_id="u1", can_start=False)
    assert gate["outcome"] == "conditional"

    # Clause 11: a relative link opens the gate panel for this candidate and environment.
    panel = parse_qs(urlparse(gate["links"]["panel"]).query)
    assert gate["links"]["panel"].startswith("/?")
    assert {k: v[0] for k, v in panel.items()} == {"tab": "code-quality", "panel": "release-gate", "project": "pizza",
                                                   "gate_candidate": SHA_CANDIDATE, "gate_env": "production"}
    # Clause 12: each finding that needs acceptance links to its own accept form.
    needing = [f for f in gate["findings"] if f["effect"] == "needs_acceptance"]
    assert needing and all(parse_qs(urlparse(f["link"]).query)["finding"] == [f["finding_id"]] for f in needing)
    assert all("link" not in f for f in gate["findings"] if f["effect"] != "needs_acceptance")

    # An incomplete gate still links to the panel.
    incomplete = read_gate("pizza", SHA_UNKNOWN, "production", user_id="u1", can_start=False)
    assert incomplete["outcome"] == "incomplete" and "gate_candidate=" + SHA_UNKNOWN in incomplete["links"]["panel"]


def test_queue_returns_changed_outcomes_and_ack_stops_final_ones(client):
    http_client, releases, checks, registry = client
    releases.queue_status("pizza", "production", SHA_CANDIDATE)

    # The queue is internal: the web server alone posts statuses.
    assert http_client.get("/release/status-queue").status_code == 401

    # Clause 7: the item carries the current outcome, mapped state, link and the Git source to post with.
    _finish(checks, [RISKY])
    items = http_client.get("/release/status-queue", headers=INTERNAL).json()["items"]
    assert len(items) == 1
    item = items[0]
    assert (item["outcome"], item["state"], item["context"]) == ("conditional", "pending", "release-gate/production")
    assert len(item["description"]) <= 140 and item["link"].startswith("/?")
    assert item["git_source"] == {"repository": "acme/pizza", "remote_url": None, "credential_id": "cred_1",
                                  "user_id": "u1", "host": "github.com", "path": "acme/pizza"}

    # Clause 8: once posted, the same outcome is not offered again.
    ack = {"project_id": "pizza", "environment": "production", "commit_sha": SHA_CANDIDATE,
           "state": "pending", "outcome": "conditional"}
    assert http_client.post("/release/status-queue/ack", json=ack, headers=INTERNAL).status_code == 200
    assert http_client.get("/release/status-queue", headers=INTERNAL).json()["items"] == []

    # Clause 10, F3: a failed post keeps the item queued with its reason.
    releases.queue_status("pizza", "staging", SHA_CANDIDATE)
    registry.running.append(("staging", SHA_BASE))
    failed = {**ack, "environment": "staging", "state": "pending", "outcome": "conditional", "error": "token_lacks_access"}
    assert http_client.post("/release/status-queue/ack", json=failed, headers=INTERNAL).status_code == 200
    row = [r for r in releases.pending_statuses() if r["environment"] == "staging"][0]
    assert (row["last_error"], row["attempts"], row["posted_outcome"]) == ("token_lacks_access", 1, None)
    assert [i["environment"] for i in http_client.get("/release/status-queue", headers=INTERNAL).json()["items"]] == ["staging"]

    # Clause 14: a posted pass or block is final, and old items age out of the queue.
    releases.ack_status("pizza", "staging", SHA_CANDIDATE, state="failure", outcome="block")
    assert releases.pending_statuses() == [r for r in releases.pending_statuses() if r["environment"] == "production"]
    later = datetime.now(timezone.utc) + timedelta(days=8)
    assert releases.pending_statuses(now=later) == []

    # An unknown item cannot be acknowledged.
    unknown = {**ack, "commit_sha": SHA_OTHER}
    assert http_client.post("/release/status-queue/ack", json=unknown, headers=INTERNAL).status_code == 404


def test_queue_deploy_events_record_baselines(client):
    http_client, releases, _, registry = client
    event = {"repository": "acme/pizza", "environment": "production", "commit_sha": SHA_CANDIDATE}

    assert http_client.post("/release/deploy-events", json=event).status_code == 401
    # Clauses 5-6: a successful deploy of a known commit records the environment's baseline.
    response = http_client.post("/release/deploy-events", json=event, headers=INTERNAL)
    assert response.status_code == 201
    recorded = releases.baseline("pizza", "production")
    assert (recorded["commit_sha"], recorded["user"]) == (SHA_CANDIDATE, "deployment-event")

    # F2: an unknown repository or commit is ignored with 202.
    other = http_client.post("/release/deploy-events", json={**event, "repository": "acme/other"}, headers=INTERNAL)
    assert (other.status_code, other.json()["reason"]) == (202, "unknown_repository")
    unseen = http_client.post("/release/deploy-events", json={**event, "commit_sha": SHA_UNKNOWN}, headers=INTERNAL)
    assert (unseen.status_code, unseen.json()["reason"]) == (202, "unknown_commit")
    assert releases.baseline("pizza", "production")["commit_sha"] == SHA_CANDIDATE
    # A GitLab project URL resolves to the stored host/path key.
    registry.sources.append({**SOURCE, "project_id": "pizza", "repository": "gitlab.example.com/team/pizza",
                             "remote_url": "https://gitlab.example.com/team/pizza.git"})
    gitlab = {**event, "repository": "https://gitlab.example.com/team/pizza", "environment": "staging"}
    assert http_client.post("/release/deploy-events", json=gitlab, headers=INTERNAL).status_code == 201
    assert http_client.post("/release/deploy-events", json={"repository": "acme/pizza"},
                            headers=INTERNAL).status_code == 422
