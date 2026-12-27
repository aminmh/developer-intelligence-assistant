"""What features add to the core from their entry files, and the core without them (.archcore/modules/optional-modules.spec.md)."""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

import main
from agent_tools import builtins
from inspection import impact_service
from runs import store as runs_store


def test_every_feature_tool_is_offered_once_and_the_core_keeps_its_own(monkeypatch):
    from agent_tools import contracts, frontend, knowledge, linked_api, navigation, regression, static_rules, testing

    core = {"project_structure", *(tool.name for tool in [*navigation.NAVIGATION_TOOLS, *knowledge.KNOWLEDGE_TOOLS])}
    features = {tool.name for tool in [*contracts.CONTRACT_TOOLS, *frontend.FRONTEND_TOOLS, *linked_api.LINKED_API_TOOLS, *testing.TESTING_TOOLS,
                                       *regression.REGRESSION_TOOLS, *static_rules.STATIC_RULE_TOOLS]}
    names = [tool.name for tool in builtins.builtin_tools()]
    assert set(names) == core | features and len(names) == len(set(names))
    monkeypatch.setattr(builtins, "_module_tools", {})
    assert {tool.name for tool in builtins.builtin_tools()} == core


def test_every_feature_with_background_runs_recovers_its_own(monkeypatch):
    called = []
    monkeypatch.setattr("regression.store.on_checks_interrupted", lambda runs: called.append(("checks", runs)))
    monkeypatch.setattr("regression.store.on_replays_interrupted", lambda runs: called.append(("replays", runs)))
    monkeypatch.setattr("code_quality.performance.on_runs_interrupted", lambda runs: called.append(("benchmarks", runs)))
    assert set(runs_store._HANDLERS) == {"regression_check", "regression_replay", "performance"}
    for kind in ("regression_check", "regression_replay", "performance"):
        runs_store._HANDLERS[kind]([{"id": kind}])
    assert called == [("checks", [{"id": "regression_check"}]), ("replays", [{"id": "regression_replay"}]),
                      ("benchmarks", [{"id": "performance"}])]


def test_change_impact_reads_sentry_errors_only_when_registered(monkeypatch):
    from telemetry.sentry.store import recent_symbol_errors

    assert impact_service._symbol_errors is recent_symbol_errors
    monkeypatch.setattr(impact_service, "_symbol_errors", None)
    report = {"changed": [{"canonical_symbol_id": "x"}], "impacted": []}
    impact_service._add_sentry_errors(report, impact_service._sentry_errors("shop", ["x"]))
    assert report["sentry"] == {"available": False}


@pytest.fixture
def rebuild(monkeypatch):
    """The endpoint over an in-memory job status; returns (client, statuses)."""
    from infra.settings import settings

    statuses: dict[str, dict] = {}
    monkeypatch.setattr(settings, "embedding_provider", "cohere")
    monkeypatch.setattr("index.embedding_rebuild.write_status", lambda job, **row: statuses.setdefault(job, {}).update(row))
    monkeypatch.setattr("index.embedding_rebuild.read_status", statuses.get)
    return TestClient(main.app), statuses


def _finished(client, job_id):
    for _ in range(200):
        row = client.get(f"/api/embeddings/rebuild/{job_id}").json()
        if row["status"] in ("done", "error"):
            return row
        time.sleep(0.01)
    raise AssertionError(f"the rebuild did not finish: {row}")


def test_route_feedback_rebuild_reports_its_outcome_and_can_run_again(rebuild, monkeypatch):
    client, _ = rebuild
    path, outcomes = "/api/embeddings/rebuild-route-feedback", iter([OSError("Qdrant is offline"), None])

    def run(progress):
        assert client.post(path).status_code == 409  # one at a time
        progress("embedding", 1, 2)
        if error := next(outcomes):
            raise error
        return {"collection_name": "route_feedback_new", "total": 2, "indexed": 2}

    monkeypatch.setattr("rag.router.rebuild_feedback_collection", run)
    failed = _finished(client, client.post(path).json()["job_id"])
    assert (failed["status"], failed["error"]) == ("error", "Qdrant is offline")
    for _ in range(200):  # the lock is released just after the status is written
        started = client.post(path)
        if started.status_code == 200:
            break
        time.sleep(0.01)
    done = _finished(client, started.json()["job_id"])
    assert (done["status"], done["indexed"], done["collection_name"]) == ("done", 2, "route_feedback_new")


def test_route_feedback_rebuild_needs_cohere(monkeypatch):
    from infra.settings import settings

    monkeypatch.setattr(settings, "embedding_provider", "local")
    assert TestClient(main.app).post("/api/embeddings/rebuild-route-feedback").status_code == 409
