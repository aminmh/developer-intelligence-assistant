"""Sentry trace import (C2).

Contract: .archcore/runtime-telemetry/sentry-runtime-evidence.spec.md clauses 20–29, F4.
The trace JSON follows the shape in Sentry's "Retrieve a trace" docs (nested ``children``); field
names beyond the documented ones are assumptions the first live run checks.
"""
from __future__ import annotations

import json
import socket
from urllib.parse import parse_qs, urlsplit

import pytest

from telemetry.sentry import connection as connection_mod
from telemetry.sentry.client import SentryClient, SentryRateLimited
from telemetry.sentry.connection import SentryError
from telemetry.sentry.resolve import SymbolIndex
from telemetry.sentry.spans import HandlerIndex, sql_summary, trace_rows

BASE = "https://sentry.io"
EVENTS = f"{BASE}/api/0/organizations/acme/events/"
TRACE_A, TRACE_B, TRACE_C = "a" * 32, "b" * 32, "c" * 32
SHA = "d" * 40
SECRET_SQL = "SELECT * FROM `orders` o JOIN users u ON u.id = o.user_id WHERE u.email = 'jane.doe@example.com'"


class Transport:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, url, headers):
        self.calls.append(url)
        for prefix, response in self.routes:
            if url.startswith(prefix):
                status, extra, body = response(url) if callable(response) else response
                return status, extra, json.dumps(body).encode()
        return 404, {}, b""


def _link(more):
    return (f'<{EVENTS}?cursor=0:0:1>; rel="previous"; results="false"; cursor="0:0:1", '
            f'<{EVENTS}?cursor=0:100:0>; rel="next"; results="{"true" if more else "false"}"; cursor="0:100:0"')


# --- client (T9) -----------------------------------------------------------------------------------


def test_client_lists_server_transactions_oldest_first_from_the_spans_dataset():
    transport = Transport([(EVENTS, (200, {"link": _link(False)},
                                     {"data": [{"trace": TRACE_A, "timestamp": "2026-11-27T09:00:00Z"}], "meta": {}}))])
    client = SentryClient(BASE, "t", transport=transport)
    rows = list(client.transactions("acme", "pizza-api", since="2026-11-26T00:00:00Z"))
    assert [r["trace"] for r in rows] == [TRACE_A] and client.listing_complete
    query = parse_qs(urlsplit(transport.calls[0]).query)
    assert query["dataset"] == ["spans"] and query["sort"] == ["timestamp"]
    assert query["query"] == ["is_transaction:true span.op:http.server project:pizza-api timestamp:>2026-11-26T00:00:00Z"]
    assert {"trace", "transaction", "timestamp", "release"} <= set(query["field"])


def test_client_caps_transactions_and_stops_at_the_rate_limit():
    page = {"data": [{"trace": f"{i:032x}"} for i in range(100)]}
    client = SentryClient(BASE, "t", transport=Transport([(EVENTS, (200, {"link": _link(True)}, page))]))
    assert len(list(client.transactions("acme", "p", limit=150))) == 150
    assert not client.listing_complete
    limited = SentryClient(BASE, "t", transport=Transport([(EVENTS, (200, {"link": _link(True),
                                                                           "x-sentry-rate-limit-remaining": "0"}, page))]))
    with pytest.raises(SentryRateLimited):
        list(limited.transactions("acme", "p"))


def test_client_reads_a_trace_with_the_attributes_the_mapping_needs():
    transport = Transport([(f"{BASE}/api/0/organizations/acme/trace/{TRACE_A}/", (200, {}, [{"event_id": "1" * 16}]))])
    client = SentryClient(BASE, "t", transport=transport)
    assert client.trace("acme", TRACE_A) == [{"event_id": "1" * 16}]
    attributes = parse_qs(urlsplit(transport.calls[0]).query)["additional_attributes"]
    assert {"code.function", "code.filepath", "code.lineno", "http.route", "db.system"} <= set(attributes)
    with pytest.raises(SentryError):
        client.trace("acme", "../../x")


# --- statements, handlers, rows (T10) ---------------------------------------------------------------


def test_sql_keeps_only_operation_and_table_names():
    assert sql_summary(SECRET_SQL) == ("SELECT", ["orders", "users"])
    assert sql_summary('INSERT INTO "shop"."orders" (id) VALUES (%s)') == ("INSERT", ["shop.orders"])
    assert sql_summary("update [orders] set paid = 1 where id = 9") == ("UPDATE", ["orders"])
    assert sql_summary("DELETE FROM sessions WHERE id = ?") == ("DELETE", ["sessions"])
    assert sql_summary("WITH t AS (SELECT * FROM carts) SELECT * FROM t") == ("SELECT", ["carts", "t"])
    assert sql_summary("SELECT 1") == ("SELECT", [])
    assert sql_summary(None) == ("", [])


ROUTES = [
    {"method": "POST", "path": "/orders", "action": "App\\Http\\Controllers\\OrderController@store"},
    {"method": "GET", "path": "/orders/{order}", "action": "App\\Http\\Controllers\\OrderController@show"},
    {"method": "ANY", "path": "/webhook", "action": "App\\Http\\Controllers\\HookController"},
    {"method": "GET", "path": "/about", "action": "view:about"},
]


def test_handler_from_route_or_controller_action():
    handlers = HandlerIndex(ROUTES)
    assert handlers.handler("POST", "/orders") == "App\\Http\\Controllers\\OrderController::store"
    assert handlers.handler("GET", "orders/{id}/") == "App\\Http\\Controllers\\OrderController::show"
    assert handlers.handler("PUT", "/webhook") == "App\\Http\\Controllers\\HookController::__invoke"
    assert handlers.handler("GET", "/about") is None and handlers.handler("GET", "/nowhere") is None
    assert handlers.handler("", "", "App\\Http\\Controllers\\OrderController@store") == \
        "App\\Http\\Controllers\\OrderController::store"


DEFINITIONS = [
    {"kind": "method", "fqn": "App\\Services\\OrderService::place", "symbol_id": "App\\Services\\OrderService::place",
     "file": "/app/snapshots/x/app/Services/OrderService.php", "line": 10, "end_line": 40},
]
REVISION = {"revision_id": "rev_" + "1" * 32, "state": "ready", "commit_sha": SHA, "source_archive_sha256": "f" * 64}


def _tree(start=1764234000.0):
    return [{
        "event_id": "1" * 16, "op": "http.server", "transaction": "POST /orders", "start_timestamp": start,
        "duration": 120.5, "status": "ok", "description": "POST /orders?coupon=SECRET",
        "additional_attributes": {"http.response.status_code": 201},
        "children": [{
            "event_id": "2" * 16, "op": "function", "start_timestamp": start + 0.01, "duration": 80,
            "description": "App\\Services\\OrderService::place",
            "additional_attributes": {"code.function": "place", "code.namespace": "App\\Services\\OrderService",
                                      "code.filepath": "/var/www/app/Services/OrderService.php", "code.lineno": 22},
            "children": [
                {"event_id": "3" * 16, "op": "db.sql.query", "start_timestamp": start + 0.02, "duration": 12,
                 "description": SECRET_SQL, "additional_attributes": {"db.system": "mysql"}, "children": []},
                {"event_id": "4" * 16, "op": "http.client", "start_timestamp": start + 0.05, "duration": 30,
                 "description": "POST https://pay.example/charge?card=4242", "status": "internal_error",
                 "children": []},
            ],
        }],
    }]


def test_rows_link_route_handler_method_and_tables_without_payloads():
    rows = trace_rows(_tree(), trace_id=TRACE_A, project_id="pizza", revision=REVISION,
                      symbols=SymbolIndex(DEFINITIONS), handlers=HandlerIndex(ROUTES), sample_rate=0.25)
    server, function, db, http_client = rows
    assert (server["SpanKind"], server["ParentSpanId"]) == ("Server", "")
    assert server["SpanAttributes"] == {
        "sentry.op": "http.server", "http.request.method": "POST", "http.route": "/orders",
        "http.response.status_code": "201", "indexer.symbol_id": "App\\Http\\Controllers\\OrderController::store",
        "indexer.route_id": "route:POST /orders"}
    assert server["Duration"] == 120_500_000 and server["StatusCode"] == "Ok"
    assert server["Timestamp"] == "2025-11-27 09:00:00.000000"
    assert function["ParentSpanId"] == "1" * 16
    assert function["SpanAttributes"]["indexer.symbol_id"] == "App\\Services\\OrderService::place"
    assert db["ParentSpanId"] == "2" * 16 and db["SpanKind"] == "Client"
    assert db["SpanAttributes"]["indexer.symbol_id"] == "App\\Services\\OrderService::place"  # clause 29
    assert db["SpanAttributes"]["indexer.caller.symbol_id"] == "App\\Services\\OrderService::place"
    assert json.loads(db["SpanAttributes"]["indexer.table_ids"]) == ["orders", "users"]
    assert (db["SpanAttributes"]["db.operation.name"], db["SpanAttributes"]["db.system.name"]) == ("SELECT", "mysql")
    assert "indexer.symbol_id" not in http_client["SpanAttributes"]  # clause 25: no inherited symbol
    assert http_client["StatusCode"] == "Error"
    resource = server["ResourceAttributes"]
    assert resource == {"indexer.project_id": "pizza", "indexer.revision_id": REVISION["revision_id"],
                        "indexer.code_dirty": "false", "indexer.schema.version": "indexer-telemetry-v2",
                        "indexer.source": "sentry", "service.name": "sentry", "indexer.sampling.ratio": "0.25"}
    stored = json.dumps(rows)
    for secret in ("jane.doe", "SECRET", "4242", "pay.example", "u.email", "coupon"):
        assert secret not in stored
    assert all("description" not in row and "description" not in row["SpanAttributes"] for row in rows)
    assert all(row["SpanName"] == "runtime.span" for row in rows)


def test_rows_skip_malformed_items_and_carry_no_ratio_without_a_sample_rate():
    tree = [{"event_id": "not-hex", "op": "http.server", "start_timestamp": 1.0},
            {"event_id": "5" * 16, "op": "http.server", "start_timestamp": "2026-11-27T09:00:00Z",
             "end_timestamp": "2026-11-27T09:00:00.250000Z", "transaction": "/orders/{order}",
             "additional_attributes": {"http.request.method": "GET"}}]
    rows = trace_rows(tree, trace_id=TRACE_A, project_id="pizza", revision=REVISION, symbols=None,
                      handlers=HandlerIndex(ROUTES))
    assert len(rows) == 1
    assert rows[0]["Duration"] == 250_000_000 and rows[0]["Timestamp"] == "2026-11-27 09:00:00.000000"
    assert rows[0]["SpanAttributes"]["indexer.symbol_id"] == "App\\Http\\Controllers\\OrderController::show"
    assert "indexer.sampling.ratio" not in rows[0]["ResourceAttributes"]


# --- writing and sync (T11) ------------------------------------------------------------------------


class Writer:
    def __init__(self, collector_hours=(), imported=(), fail=False):
        self.rows, self._collector, self._imported, self.fail = [], set(collector_hours), set(imported), fail

    def imported_traces(self, project_id, revision_id, trace_ids):
        return {t for t in trace_ids if t in self._imported}

    def collector_hours(self, project_id, revision_id, first, last):
        return set(self._collector)

    def write(self, rows):
        if self.fail:
            raise RuntimeError("clickhouse down")
        self.rows.extend(rows)
        return len(rows)


class Registry:
    def get(self, project_id, sha):
        return REVISION if sha == SHA else {"state": "awaiting_source"}

    def latest_ready(self, project_id):
        return REVISION


def _sentry(transactions, traces, *, issues=None, rate_limited_after=None):
    calls = {"n": 0}

    def trace(url):
        trace_id = url.split("/trace/")[1].split("/")[0]
        calls["n"] += 1
        if rate_limited_after is not None and calls["n"] > rate_limited_after:
            return 429, {}, {}
        return traces.get(trace_id, (500, {}, {}))

    issues_url = f"{BASE}/api/0/organizations/acme/issues/"
    return Transport([(f"{BASE}/api/0/projects/", (200, {}, {"id": "42"})),
                      (issues_url + "?", (200, {"link": ""}, issues or [])),
                      (EVENTS, (200, {"link": _link(False)}, {"data": transactions})),
                      (f"{BASE}/api/0/organizations/acme/trace/", trace)])


def _deps(tmp_path, transport, writer, monkeypatch):
    from runs.store import RunStore
    from telemetry.sentry.connection import SentryConnectionStore
    from telemetry.sentry.store import SentryIssueStore
    from telemetry.sentry.sync import SyncDeps

    monkeypatch.setattr(connection_mod.socket, "getaddrinfo",
                        lambda host, port, **_k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))])
    deps = SyncDeps(connections=SentryConnectionStore(tmp_path / "sentry.sqlite"),
                    issues=SentryIssueStore(tmp_path / "sentry.sqlite"), runs=RunStore(tmp_path / "runs.sqlite"),
                    registry=Registry(), client=lambda base, token: SentryClient(base, token, transport=transport),
                    definitions=lambda _p, _r: DEFINITIONS, routes=lambda _p, _r: ROUTES,
                    symbol_collection=lambda _p, r: "sym_" + r["revision_id"],
                    write_vectors=lambda *a, **k: 0, write_symbols=lambda *a, **k: 0, span_writer=lambda: writer)
    deps.connections.save("pizza", {"organization": "acme", "sentry_project": "pizza-api",
                                    "credential_id": "6f1c2d6e-58c4-4e0b-9a8a-2a3c3c1f9b10", "traces_sample_rate": 0.5})
    return deps


TRANSACTIONS = [{"trace": TRACE_A, "timestamp": "2026-11-27T09:00:00Z", "release": f"pizza@{SHA}"},
                {"trace": TRACE_B, "timestamp": "2026-11-27T09:05:00Z", "release": f"pizza@{SHA}"},
                {"trace": TRACE_C, "timestamp": "2026-11-27T09:10:00Z", "release": f"pizza@{SHA}"}]


def test_sync_writes_traces_after_errors_and_advances_the_trace_cursor(tmp_path, monkeypatch):
    from telemetry.sentry.sync import claim_sync, run_sync

    writer = Writer()
    traces = {t: (200, {}, _tree()) for t in (TRACE_A, TRACE_B, TRACE_C)}
    deps = _deps(tmp_path, _sentry(TRANSACTIONS, traces), writer, monkeypatch)
    run_id = claim_sync("pizza", deps)
    result = run_sync("pizza", "t", run_id, deps)
    assert result["status"] == "succeeded" and result["error_code"] is None
    assert result["traces"]["stored"] == 3 and result["traces"]["spans"] == 12
    assert {row["TraceId"] for row in writer.rows} == {TRACE_A, TRACE_B, TRACE_C}
    assert {row["ResourceAttributes"]["indexer.sampling.ratio"] for row in writer.rows} == {"0.5"}
    assert deps.issues.trace_cursor("pizza") == "2026-11-27T09:10:00Z"
    assert deps.runs.get(run_id)["detail"] == "0 issues, 3 traces stored"


def test_sync_skips_collector_hours_and_traces_already_imported(tmp_path, monkeypatch):
    from telemetry.sentry.spans import hour_of
    from telemetry.sentry.sync import claim_sync, run_sync

    hour = hour_of(trace_rows(_tree(), trace_id=TRACE_A, project_id="p", revision=REVISION, symbols=None,
                              handlers=None)[0])
    writer = Writer(collector_hours={hour}, imported={TRACE_B})
    traces = {t: (200, {}, _tree()) for t in (TRACE_A, TRACE_C)}
    deps = _deps(tmp_path, _sentry(TRANSACTIONS, traces), writer, monkeypatch)
    result = run_sync("pizza", "t", claim_sync("pizza", deps), deps)
    assert writer.rows == []  # clause 27: the collector's hour wins
    assert (result["traces"]["already_imported"], result["traces"]["collector_hours"]) == (1, 8)


def test_sync_trace_cursor_stops_before_a_trace_that_could_not_be_read(tmp_path, monkeypatch):
    from telemetry.sentry.sync import claim_sync, run_sync

    traces = {TRACE_A: (200, {}, _tree()), TRACE_C: (200, {}, _tree())}  # TRACE_B fails
    deps = _deps(tmp_path, _sentry(TRANSACTIONS, traces), Writer(), monkeypatch)
    result = run_sync("pizza", "t", claim_sync("pizza", deps), deps)
    assert (result["traces"]["stored"], result["traces"]["skipped"]) == (2, 1)
    assert deps.issues.trace_cursor("pizza") == "2026-11-27T09:00:00Z"


def test_sync_rate_limited_traces_keep_progress_up_to_the_limit(tmp_path, monkeypatch):
    from telemetry.sentry.sync import claim_sync, run_sync

    traces = {t: (200, {}, _tree()) for t in (TRACE_A, TRACE_B, TRACE_C)}
    deps = _deps(tmp_path, _sentry(TRANSACTIONS, traces, rate_limited_after=1), Writer(), monkeypatch)
    result = run_sync("pizza", "t", claim_sync("pizza", deps), deps)
    assert (result["status"], result["error_code"]) == ("succeeded", "sentry_rate_limited")
    assert deps.issues.trace_cursor("pizza") == "2026-11-27T09:00:00Z"


def test_write_failure_fails_only_the_trace_import(tmp_path, monkeypatch):
    from telemetry.sentry.sync import claim_sync, run_sync

    issue = {"id": "42", "count": "1", "lastSeen": "2026-11-27T09:30:00Z", "metadata": {"type": "E", "value": "x"}}
    transport = _sentry(TRANSACTIONS, {TRACE_A: (200, {}, _tree())}, issues=[issue])
    transport.routes.insert(0, (f"{BASE}/api/0/organizations/acme/issues/42/events/latest/", (200, {}, {"entries": []})))
    deps = _deps(tmp_path, transport, Writer(fail=True), monkeypatch)
    run_id = claim_sync("pizza", deps)
    result = run_sync("pizza", "t", run_id, deps)
    assert (result["status"], result["error_code"], result["stored"]) == ("succeeded", "sentry_traces_failed", 1)
    assert [i["issue_id"] for i in deps.issues.issues("pizza")] == ["42"]  # F4
    assert deps.issues.trace_cursor("pizza") is None
    assert deps.runs.get(run_id)["error_code"] == "sentry_traces_failed"


def test_write_rejects_an_invalid_sample_rate(tmp_path, monkeypatch):
    deps = _deps(tmp_path, _sentry([], {}), Writer(), monkeypatch)
    for rate in (0, 1.5, "0.5", True):
        with pytest.raises(SentryError, match="sample rate"):
            deps.connections.save("pizza", {"organization": "acme", "sentry_project": "pizza-api",
                                            "credential_id": "6f1c2d6e-58c4-4e0b-9a8a-2a3c3c1f9b10",
                                            "traces_sample_rate": rate})
    assert deps.connections.get("pizza")["traces_sample_rate"] == 0.5


def test_write_span_writer_sends_one_json_row_per_span_to_the_span_table():
    from telemetry.sentry.spans import SpanWriter

    calls = []

    class Client:
        database, table = "otel", "otel_spans_full"

        def execute(self, sql, body=None, timeout=15):
            calls.append((sql, body))

        def rows(self, sql, project_id, revision_id, extra=None):
            calls.append((sql, extra))
            return [{"trace_id": TRACE_A}]

    writer = SpanWriter(Client())
    rows = trace_rows(_tree(), trace_id=TRACE_A, project_id="pizza", revision=REVISION, symbols=None, handlers=None)
    assert writer.write(rows) == 4
    sql, body = calls[0]
    assert sql.startswith("INSERT INTO `otel`.`otel_spans_full` (Timestamp, TraceId") and "JSONEachRow" in sql
    lines = body.decode().splitlines()
    assert len(lines) == 4 and json.loads(lines[0])["SpanName"] == "runtime.span"
    assert writer.imported_traces("pizza", "rev", [TRACE_A, "x'); DROP"]) == {TRACE_A}
    assert calls[1][1] == {"param_trace_ids": f"['{TRACE_A}']"}
