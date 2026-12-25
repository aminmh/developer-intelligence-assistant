"""Phase 4: Sentry evidence in business-rule health, change impact and the Runtime summary
(.archcore/runtime-telemetry/sentry-runtime-evidence.spec.md clauses 30-33)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from code_quality.rule_assist import runtime_health
from inspection import impact_service
from telemetry.sentry.spans import span_sources
from telemetry.sentry.store import SentryIssueStore, recent_symbol_errors

PROJECT = "pizza"


def _ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000000Z")


def _issue(issue_id: str, symbol_id: str | None, count: int, last_seen: str) -> dict:
    frames = [{"path": "app/Http/OrderController.php", "line": 10, "symbol_id": symbol_id}] if symbol_id else []
    return {"issue_id": issue_id, "exception_type": "RuntimeException", "normalized_message": "boom <n>",
            "frames": frames, "count": count, "first_seen": last_seen, "last_seen": last_seen,
            "permalink": f"https://sentry.io/issues/{issue_id}/", "release": "abc", "environment": "production"}


@pytest.fixture
def store(tmp_path):
    store = SentryIssueStore(tmp_path / "sentry.sqlite")
    store.upsert(PROJECT, _issue("1", "App\\OrderController::store", 7, _ago(1)), "rev_1", False)
    store.upsert(PROJECT, _issue("2", "App\\OrderController::store", 3, _ago(2)), "rev_2", False)
    store.upsert(PROJECT, _issue("3", "App\\Pizza::sizes", 5, _ago(40)), "rev_1", False)  # too old
    store.upsert(PROJECT, _issue("4", None, 9, _ago(1)), "rev_1", False)  # unresolved frame
    store.upsert("other", _issue("5", "App\\OrderController::store", 1, _ago(1)), "rev_9", False)
    return store


def test_errors_by_symbol_counts_recent_issues_across_revisions(store):
    errors = store.errors_by_symbol(PROJECT)
    assert set(errors) == {"App\\OrderController::store"}
    found = errors["App\\OrderController::store"]
    assert found["issues"] == 2 and found["events"] == 10 and found["issue_ids"] == ["1", "2"]
    assert _ago(1.1) < found["last_seen"] < _ago(0.9)  # issue 1 is the newer one
    assert store.errors_by_symbol(PROJECT, ["App\\Pizza::sizes"]) == {}
    assert store.errors_by_symbol(PROJECT, []) == {}
    assert set(store.errors_by_symbol(PROJECT, ["App\\Pizza::sizes"], days=60)) == {"App\\Pizza::sizes"}


class _Index:
    def __init__(self, links):
        self._links = links

    def links(self, project_id, states):
        return [{"doc_id": doc, "symbol_id": symbol} for doc, symbol in self._links]

    def documents(self, project_id):
        return [{"doc_id": doc, "title": doc, "url": ""} for doc in sorted({d for d, _ in self._links})]


def test_rule_health_errors_reported_per_rule(store):
    index = _Index([("orders", "App\\OrderController::store"), ("orders", "route:POST /orders"),
                    ("menu", "App\\Pizza::sizes")])
    runtime = {"symbols": [{"symbol_id": "App\\OrderController::store", "runs": 10, "failures": 0}], "routes": [], "tables": []}
    rules = {r["doc_id"]: r for r in runtime_health(PROJECT, runtime, index=index,
                                                    sentry_errors=store.errors_by_symbol(PROJECT))["rules"]}
    # Errors seen are reported on their own and never change the span failure rate (clause 30).
    assert rules["orders"]["failures"] == 0 and rules["orders"]["error_rate"] == 0.0
    assert rules["orders"]["errors_reported"] == {"symbols": 1, "issues": 2, "events": 10,
                                                  "last_seen": store.errors_by_symbol(PROJECT)["App\\OrderController::store"]["last_seen"]}
    assert rules["menu"]["errors_reported"] is None
    # Without Sentry data the report is unchanged.
    assert runtime_health(PROJECT, runtime, index=index)["rules"][0]["errors_reported"] is None


def test_impact_flags_changed_and_impacted_symbols(store, monkeypatch):
    report = {"changed": [{"canonical_symbol_id": "App\\OrderController::store"}],
              "impacted": [{"canonical_symbol_id": "App\\Pizza::sizes"}, {"canonical_symbol_id": None}]}
    monkeypatch.setattr("telemetry.sentry.store.SentryIssueStore", lambda: store)
    monkeypatch.setattr(impact_service, "_symbol_errors", recent_symbol_errors)
    impact_service._add_sentry_errors(report, impact_service._sentry_errors(PROJECT, [
        "App\\OrderController::store", "App\\Pizza::sizes", None]))
    assert report["changed"][0]["sentry_errors"]["issues"] == 2
    assert "sentry_errors" not in report["impacted"][0] and "sentry_errors" not in report["impacted"][1]
    assert report["sentry"] == {"available": True, "window_days": 14, "symbols_with_errors": 1}


def test_impact_stands_without_the_sentry_store(monkeypatch):
    # Clause 33: an unreadable store leaves the report as it was, marked unavailable.
    class Broken:
        def __init__(self, *args, **kwargs):
            raise OSError("disk")

    monkeypatch.setattr("telemetry.sentry.store.SentryIssueStore", Broken)
    monkeypatch.setattr(impact_service, "_symbol_errors", recent_symbol_errors)
    assert impact_service._sentry_errors(PROJECT, ["x"]) is None
    report = {"changed": [{"canonical_symbol_id": "x"}], "impacted": []}
    impact_service._add_sentry_errors(report, None)
    assert report["sentry"] == {"available": False} and "sentry_errors" not in report["changed"][0]


def test_rule_health_route_stands_without_the_sentry_store(monkeypatch):
    from code_quality import business_rules_http

    class Broken:
        def __init__(self, *args, **kwargs):
            raise OSError("disk")

    monkeypatch.setattr("telemetry.sentry.store.SentryIssueStore", Broken)
    assert business_rules_http._sentry_errors(PROJECT) == {}


class _ClickHouse:
    database, table = "otel", "otel_spans_full"

    def __init__(self, rows=None, fail=False):
        self.result, self.fail, self.sql = rows or [], fail, []

    def rows(self, sql, project_id, revision_id, extra=None):
        self.sql.append((sql, project_id, revision_id))
        if self.fail:
            raise OSError("down")
        return self.result


def test_span_sources_splits_collector_and_sentry():
    client = _ClickHouse([{"sentry": 0, "spans": "120"}, {"sentry": 1, "spans": "30"}])
    assert span_sources(client, PROJECT, "rev_1") == {"collector": 120, "sentry": 30}
    sql, project, revision = client.sql[0]
    assert "Eligible" in sql and "`otel`.`otel_spans_full`" in sql and (project, revision) == (PROJECT, "rev_1")
    assert span_sources(_ClickHouse(fail=True), PROJECT, "rev_1") is None
    assert span_sources(_ClickHouse([]), PROJECT, "rev_1") == {"collector": 0, "sentry": 0}
