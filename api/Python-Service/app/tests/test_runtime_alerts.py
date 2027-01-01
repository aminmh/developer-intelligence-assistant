"""Performance alerts of Runtime (.archcore/runtime-telemetry/runtime-performance-alerts.spec.md)."""
from __future__ import annotations

import asyncio
from email.message import Message
import json
import threading
import time
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from telemetry import alerts
from telemetry.alert_store import DESKTOP, KEEP_SECONDS, AlertStore
from telemetry.registry import SnapshotRegistry

SETTINGS = {name: default for name, (default, _low, _high) in alerts.LIMITS.items()} | {"enabled": True, "enabled_at": 1.0}
USERS, ORDERS, SESSIONS = '["app.users"]', '["app.orders"]', '["app.sessions"]'


def request(number=1, **values):
    return {"project_id": "shop", "revision_id": "rev_" + "a" * 32, "trace_id": f"{number:032x}", "started": 1000,
            "duration_ms": 100.0, "route": "/orders", "method": "GET", "memory_bytes": None, **values}


def database(*groups, total=50.0):
    return {"database_ms": total, "query_groups": [list(group) for group in groups]}


class Client:
    configured, database, table = True, "telemetry", "otel_spans_full"

    def __init__(self, requests=(), databases=None, error=None):
        self.requests, self.databases, self.error, self.queries = list(requests), databases or {}, error, []

    def unscoped_rows(self, sql):
        self.queries.append(sql)
        if self.error:
            raise self.error
        if "SpanKind = 'Server'" in sql:
            return self.requests
        return [{"trace_id": trace, **row} for trace, row in self.databases.items() if trace in sql]


class Registry:
    def __init__(self, settings=None, indexed=True):
        self.value, self.indexed = settings or SETTINGS, indexed

    def get_runtime_setting(self, _key):
        return {"value": self.value}

    def get_by_revision_id(self, _project, _revision):
        return {"state": "ready"} if self.indexed else None


@pytest.fixture
def published(monkeypatch):
    calls = []
    monkeypatch.setattr("telemetry.events.publish_runtime_alert", lambda: calls.append("alert"))
    return calls


def worker(tmp_path, client, registry=None, ready=True):
    return alerts.AlertWorker(lambda: ready, AlertStore(tmp_path / "alerts.sqlite"), registry or Registry(), lambda: client)


# --- judging ---

@pytest.mark.parametrize("values, groups, kinds", [
    ({"duration_ms": 1000.0}, [], []),
    ({"duration_ms": 1000.1}, [], ["slow_request"]),
    ({"memory_bytes": 128 * 1024 * 1024}, [], []),
    ({"memory_bytes": str(129 * 1024 * 1024)}, [], ["high_memory"]),
    ({}, [("SELECT", ORDERS, "App\\R::find", 1, 200, 200)], []),
    ({}, [("SELECT", ORDERS, "App\\R::find", 1, 201, 201)], ["slow_query"]),
    ({}, [("SELECT", USERS, "App\\R::find", 9, 20, 3)], []),
    ({}, [("SELECT", USERS, "App\\R::find", "10", 20, 3)], ["repeated_query"]),
])
def test_each_limit(values, groups, kinds):
    assert [item["kind"] for item in alerts.evaluate(request(**values), database(*groups), SETTINGS)] == kinds


def test_framework_queries_and_groups_without_tables_do_not_count():
    groups = [("SELECT", SESSIONS, "", 50, 900, 500), ("GET", "", "", 400, 80, 1), ("GET", "not json", "", 400, 80, 1)]
    assert alerts.evaluate(request(), database(*groups), SETTINGS) == []
    # Application code that reads a framework table is application work.
    assert alerts.evaluate(request(), database(("SELECT", SESSIONS, "App\\A::b", 50, 90, 5)), SETTINGS)


def test_the_text_names_the_worst_problem_first_and_holds_no_query():
    slow = request(duration_ms=2400.0)
    rows = database(("SELECT", USERS, "App\\R::find", 48, 610, 20), ("SELECT", ORDERS, "App\\R::all", 1, 850, 850), total=1872)
    problems = alerts.evaluate(slow, rows, SETTINGS)
    assert [item["kind"] for item in problems] == ["repeated_query", "slow_query", "slow_request"]
    alert = alerts._alert(slow, rows, problems)
    assert alert["title"] == "GET /orders: SELECT on users ran 48 times (610 ms)"
    assert alert["body"] == "SELECT on orders took 850 ms · Took 2.4 s · Database 78% of the time · Project shop"
    assert alert["panel"] == "database"
    only_slow = alerts._alert(slow, None, alerts.evaluate(slow, None, SETTINGS))
    assert (only_slow["title"], only_slow["panel"]) == ("GET /orders took 2.4 s", "overview")


# --- queries ---

def test_no_new_request_reads_no_database_span(tmp_path, published):
    client = Client()
    assert worker(tmp_path, client).step() == alerts.SCAN_SECONDS
    assert len(client.queries) == 1 and published == []


def test_every_query_is_limited_and_skips_benchmarks_old_and_unfinished_requests():
    client = Client([request()])
    alerts.database_groups(client, alerts.new_requests(client, 1234.9, {}), SETTINGS)
    first, second = client.queries
    for sql in client.queries:
        assert sql.endswith(alerts.QUERY_LIMITS) and "Eligible" in sql
    assert "indexer.benchmark_run_id'] = ''" in first and "fromUnixTimestamp(1234)" in first
    assert "INTERVAL 10 MINUTE" in first and "INTERVAL 10 SECOND" in first
    assert "fromUnixTimestamp(1000)" in second and f"'{request()['trace_id']}'" in second


def test_a_request_is_checked_once_and_at_most_500_per_scan(tmp_path, published):
    client = Client([request(number) for number in range(1, 702)])
    subject = worker(tmp_path, client)
    subject.step(); subject.step(); subject.step()
    assert [sql.count("'" + "0" * 20) for sql in client.queries if "query_groups" in sql] == [500, 201]


def test_checked_requests_are_bounded(tmp_path, published, monkeypatch):
    monkeypatch.setattr(alerts, "MAX_CHECKED", 5)
    subject = worker(tmp_path, Client([request(number) for number in range(1, 21)]))
    subject.step()
    assert len(subject._checked) == 5


def test_a_trace_id_that_is_not_hexadecimal_never_reaches_a_query():
    client = Client([request(trace_id="x' OR 1=1 --"), request(2)])
    assert [row["trace_id"] for row in alerts.new_requests(client, 0, {})] == [f"{2:032x}"]


# --- alerts ---

def test_the_same_problem_stays_quiet_also_after_a_restart(tmp_path, published):
    first = worker(tmp_path, Client([request(1, duration_ms=3000.0)]))
    first.step()
    restarted = worker(tmp_path, Client([request(2, duration_ms=5000.0), request(3, duration_ms=5000.0, route="/users")]))
    restarted.step()
    titles = [item["title"] for item in AlertStore(tmp_path / "alerts.sqlite").after(0)]
    assert titles == ["GET /orders took 3.0 s", "GET /users took 5.0 s"] and published == ["alert", "alert"]


def test_quiet_time_ends(tmp_path):
    store = AlertStore(tmp_path / "alerts.sqlite")
    assert store.take_unless_quiet("shop", ["a", "a"], 60, now=1000) == {"a"}
    assert store.take_unless_quiet("shop", ["a", "b"], 60, now=1059) == {"b"}
    assert store.take_unless_quiet("blog", ["a"], 60, now=1059) == {"a"}
    assert store.take_unless_quiet("shop", ["a"], 60, now=1060) == {"a"}


def test_one_route_reports_its_worst_request(tmp_path, published):
    worker(tmp_path, Client([request(1, duration_ms=1500.0), request(2, duration_ms=9000.0)])).step()
    assert [item["title"] for item in AlertStore(tmp_path / "alerts.sqlite").after(0)] == ["GET /orders took 9.0 s"]


def test_many_problems_become_three_alerts_and_a_summary_per_project(tmp_path, published):
    rows = [request(number, duration_ms=2000.0 + number, route=f"/r{number}") for number in range(1, 7)]
    rows.append(request(9, duration_ms=1100.0, project_id="blog"))
    worker(tmp_path, Client(rows)).step()
    found = AlertStore(tmp_path / "alerts.sqlite").after(0)
    assert [item["title"] for item in found] == ["GET /r6 took 2.0 s", "GET /r5 took 2.0 s", "GET /r4 took 2.0 s",
                                                 "3 more requests with problems", "1 more request with a problem"]
    assert found[3]["trace_id"] is None and found[4]["project_id"] == "blog" and published == ["alert"]


def test_a_revision_runtime_cannot_open_raises_no_alert(tmp_path, published):
    worker(tmp_path, Client([request(duration_ms=3000.0)]), Registry(indexed=False)).step()
    assert AlertStore(tmp_path / "alerts.sqlite").after(0) == [] and published == []


# --- the worker ---

def test_nothing_is_read_while_alerts_are_off_or_the_table_is_not_ready(tmp_path):
    client = Client([request(duration_ms=3000.0)])
    worker(tmp_path, client, Registry({**SETTINGS, "enabled": False})).step()
    worker(tmp_path, client, ready=False).step()
    assert client.queries == []


def test_failed_scans_wait_longer_and_recover(tmp_path, published):
    headers = Message()
    headers["X-ClickHouse-Exception-Code"] = "241"
    client = Client([request(duration_ms=3000.0)], error=HTTPError("http://clickhouse", 500, "secret", headers, None))
    subject = worker(tmp_path, client)
    assert [subject.step() for _ in range(6)] == [60, 120, 240, 480, 600, 600]
    assert subject.paused["reason"] == "ClickHouse stopped the check because it is short of memory."
    client.error = None
    assert subject.step() == alerts.SCAN_SECONDS and subject.paused is None and published == ["alert"]


# --- settings ---

def test_settings_are_off_by_default_validated_and_start_from_now(tmp_path):
    registry = SnapshotRegistry(tmp_path)
    assert alerts.alert_settings(registry) == {name: SETTINGS[name] for name in alerts.LIMITS} | {"enabled": False, "enabled_at": None}
    before = time.time()
    saved = alerts.update_alert_settings({"enabled": True, "query_ms": 50}, registry)
    assert saved["query_ms"] == 50 and saved["enabled_at"] >= before
    assert alerts.update_alert_settings({"request_ms": 500}, registry)["enabled_at"] == saved["enabled_at"]
    for wrong in ({"query_ms": 1}, {"query_ms": True}, {"query_ms": "50"}, {"enabled": 1}, {"enabled_at": 0}, []):
        with pytest.raises(ValueError):
            alerts.update_alert_settings(wrong, registry)


# --- claims ---

def _stored(tmp_path, now=None):
    store = AlertStore(tmp_path / "alerts.sqlite")
    store.add([{"project_id": "shop", "revision_id": "r", "kind": "slow_request", "title": "t", "body": "b"}], now)
    return store, store.after(0)[-1]["id"]


def test_each_user_shows_an_alert_once_and_the_desktop_only_when_no_browser_did(tmp_path):
    store, shown = _stored(tmp_path)
    assert [store.claim(shown, who) for who in ("ann", "ann", "ben", DESKTOP)] == [True, False, True, False]
    store, missed = _stored(tmp_path)
    assert [store.claim(missed, who) for who in (DESKTOP, "ann", DESKTOP)] == [True, False, False]
    assert store.claim("alert_unknown", "ann") is False


def test_a_race_of_tabs_and_the_desktop_has_one_winner(tmp_path):
    store, alert_id = _stored(tmp_path)
    won, barrier = [], threading.Barrier(12)

    def go(who):
        barrier.wait()
        if AlertStore(store.path).claim(alert_id, who):
            won.append(who)

    threads = [threading.Thread(target=go, args=(who,)) for who in ["ann", DESKTOP] * 6]
    [item.start() for item in threads]; [item.join() for item in threads]
    assert len(won) == 1


def test_unclaimed_alerts_have_an_age_range_and_old_ones_are_removed(tmp_path):
    store, alert_id = _stored(tmp_path, now=1000)
    assert [len(store.unclaimed(10, 120, now=at)) for at in (1009, 1010, 1120, 1121)] == [0, 1, 1, 0]
    store.claim(alert_id, "ann")
    assert store.unclaimed(10, 120, now=1010) == []
    _stored(tmp_path, now=1001 + KEEP_SECONDS)
    assert store.get(alert_id) is None and store.latest_seq() == 2


# --- the event ---

def test_an_alert_event_does_not_wait_for_the_update_interval():
    from telemetry.events import publish_runtime_alert, publish_runtime_update, runtime_events

    async def scenario():
        stream = runtime_events(min_interval=0.3)
        await stream.__anext__()
        publish_runtime_update()
        assert "runtime.updated" in await asyncio.wait_for(stream.__anext__(), 0.1)
        publish_runtime_update(); publish_runtime_alert()
        assert await asyncio.wait_for(stream.__anext__(), 0.1) == 'event: runtime.alert\ndata: {"type":"runtime.alert"}\n\n'
        assert "runtime.updated" in await asyncio.wait_for(stream.__anext__(), 1)
        await stream.aclose()

    asyncio.run(scenario())


# --- the addresses ---

def test_addresses(tmp_path, monkeypatch):
    from fastapi import HTTPException
    from telemetry import runtime_http as http

    monkeypatch.setattr(http, "authorize_internal", lambda _request: None)
    monkeypatch.setattr("telemetry.alert_store.store_path", lambda: tmp_path / "alerts.sqlite")
    asked = SimpleNamespace()
    assert http.runtime_alerts(asked) == {"alerts": [], "cursor": 0}
    _store, alert_id = _stored(tmp_path)
    assert http.runtime_alerts(asked) == {"alerts": [], "cursor": 1}
    assert [item["id"] for item in http.runtime_alerts(asked, after=0)["alerts"]] == [alert_id]
    assert http.claim_runtime_alert(alert_id, asked, {"claimer": "ann"}) == {"claimed": True}
    for call in (lambda: http.runtime_alert("alert_unknown", asked), lambda: http.claim_runtime_alert(alert_id, asked, {})):
        with pytest.raises(HTTPException):
            call()
