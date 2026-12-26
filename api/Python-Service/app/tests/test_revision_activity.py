"""The revision that is receiving traces is marked on the Runtime project list."""

from __future__ import annotations

from telemetry import revision_activity as activity
from telemetry.revision_activity import revision_activity, unindexed_revisions, with_activity

R1, R2 = "rev_" + "a" * 32, "rev_" + "b" * 32


class Runtime:
    configured, database, table = True, "otel", "otel_spans_full"

    def __init__(self, rows):
        self.rows, self.queries = rows, []

    def unscoped_rows(self, sql):
        self.queries.append(sql)
        if isinstance(self.rows, Exception):
            raise self.rows
        return self.rows


def setup_function():
    activity._cache.clear()


def test_activity_is_keyed_by_project_and_revision_and_marks_last_server_span():
    runtime = Runtime([{"project_id": "skiplanner", "revision_id": R2, "last_span_at": "2026-12-17 10:05:03.123456789", "server_spans": "42"},
                       {"project_id": "skiplanner", "revision_id": "not-a-revision", "last_span_at": "x", "server_spans": 1}])
    result = revision_activity(["skiplanner", "skiplanner"], runtime=runtime)
    assert result == {("skiplanner", R2): {"last_span_at": "2026-12-17T10:05:03Z", "server_spans": 42}}
    sql = runtime.queries[0]
    assert "ProjectId IN ('skiplanner')" in sql and "SpanKind = 'Server'" in sql and "Eligible" in sql and "GROUP BY ProjectId, RevisionId" in sql


def test_project_ids_that_are_not_plain_identifiers_never_reach_sql():
    runtime = Runtime([])
    assert revision_activity(["x'; DROP TABLE t; --", ""], runtime=runtime) == {} and not runtime.queries


def test_unreadable_telemetry_leaves_the_inventory_without_activity():
    assert revision_activity(["skiplanner"], runtime=Runtime(OSError("down"))) == {}
    unconfigured = Runtime([])
    unconfigured.configured = False
    assert revision_activity(["skiplanner"], runtime=unconfigured) == {}


def test_projects_get_a_telemetry_field_only_for_indexed_revisions():
    runtime = Runtime([{"project_id": "skiplanner", "revision_id": R2, "last_span_at": "2026-12-17 10:05:03", "server_spans": 7}])
    projects = [{"project_id": "skiplanner", "revision_id": R1}, {"project_id": "skiplanner", "revision_id": R2},
                {"project_id": "skiplanner", "revision_id": None}]
    enriched = with_activity(projects, runtime=runtime)
    assert enriched[0]["telemetry"] is None
    assert enriched[1]["telemetry"] == {"last_span_at": "2026-12-17T10:05:03Z", "server_spans": 7}
    assert "telemetry" not in enriched[2]


def test_traces_under_a_revision_the_registry_does_not_know_are_reported_as_unindexed():
    gone = "rev_" + "c" * 32
    runtime = Runtime([
        {"project_id": "skiplanner", "revision_id": R1, "last_span_at": "2026-12-17 09:00:00", "server_spans": 4},
        {"project_id": "skiplanner", "revision_id": gone, "last_span_at": "2026-12-17 10:00:00", "server_spans": 38},
        {"project_id": "skiplanner", "revision_id": R2, "last_span_at": "2026-12-17 11:00:00", "server_spans": 1},
    ])
    projects = [{"project_id": "skiplanner", "revision_id": R1}, {"project_id": "skiplanner", "revision_id": R2}]
    assert unindexed_revisions(projects, runtime=runtime) == [
        {"project_id": "skiplanner", "revision_id": gone, "last_span_at": "2026-12-17T10:00:00Z", "server_spans": 38}]
    assert unindexed_revisions([], runtime=Runtime([])) == []


def test_the_project_list_works_without_the_runtime_module(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from telemetry import http

    projects = [{"project_id": "shop", "revision_id": "rev_" + "a" * 32}]
    monkeypatch.setenv("RAG_CALLBACK_SECRET", "s" * 40)
    monkeypatch.setattr(http, "get_registry", lambda: type("Registry", (), {"runtime_projects": lambda self: projects})())
    app = FastAPI()
    app.include_router(http.project_list_router)
    client = TestClient(app, headers={"X-Internal-Secret": "s" * 40})

    monkeypatch.setattr(http, "_revision_activity", None)
    assert client.get("/telemetry/runtime/projects").json() == projects
    http.report_revision_activity(lambda rows: [{**row, "telemetry": None} for row in rows])
    assert client.get("/telemetry/runtime/projects").json() == [{**projects[0], "telemetry": None}]
