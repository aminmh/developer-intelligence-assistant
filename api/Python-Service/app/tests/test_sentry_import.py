"""Sentry error import.

Contract: .archcore/runtime-telemetry/sentry-runtime-evidence.spec.md
Fixtures follow the response shapes in Sentry's API docs (docs.sentry.io/api, 2026-11-28).
"""
from __future__ import annotations

import json
import socket
from types import SimpleNamespace

import pytest

from telemetry.sentry import connection as connection_mod
from telemetry.sentry.client import SentryClient, SentryRateLimited
from telemetry.sentry.connection import SentryConnectionStore, SentryError, normalize_base_url
from telemetry.sentry.errors import normalize_message, summarize
from telemetry.sentry.resolve import SymbolIndex, resolve_revision

SHA = "a" * 40
CRED = "6f1c2d6e-58c4-4e0b-9a8a-2a3c3c1f9b10"
SECRET_MESSAGE = "Order 4711 for jane.doe@example.com failed: card 'tok_live_9f8e7d' declined at https://pay.example.com/v1/charge?id=99"


def _addresses(*ips):
    return lambda host, port, **_k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 443)) for ip in ips]


@pytest.fixture
def public_dns(monkeypatch):
    monkeypatch.setattr(connection_mod.socket, "getaddrinfo", _addresses("93.184.216.34"))
    monkeypatch.delenv("SENTRY_ALLOW_PRIVATE_HOSTS", raising=False)


# --- connection (T1) --------------------------------------------------------------------------------


def test_connection_stores_only_where_to_read(public_dns, tmp_path):
    store = SentryConnectionStore(tmp_path / "sentry.sqlite")
    saved = store.save("pizza", {"base_url": "https://sentry.io/", "organization": "acme",
                                 "sentry_project": "pizza-api", "credential_id": CRED})
    assert saved["base_url"] == "https://sentry.io"
    assert set(saved) == {"base_url", "organization", "sentry_project", "credential_id", "traces_sample_rate",
                          "updated_at"}
    assert saved["traces_sample_rate"] is None
    with pytest.raises(SentryError) as error:
        store.save("pizza", {"organization": "acme", "sentry_project": "p", "credential_id": CRED, "token": "sntrys_x"})
    assert error.value.code == "sentry_connection_invalid"
    raw = (tmp_path / "sentry.sqlite").read_bytes()
    assert b"sntrys_x" not in raw
    assert store.delete("pizza") and store.get("pizza") is None


def test_connection_refuses_bad_slugs_and_credentials(public_dns, tmp_path):
    store = SentryConnectionStore(tmp_path / "sentry.sqlite")
    for value in ({"organization": "Acme Corp", "sentry_project": "p", "credential_id": CRED},
                  {"organization": "acme", "sentry_project": "p", "credential_id": "not-a-uuid"}):
        with pytest.raises(SentryError):
            store.save("pizza", value)


def test_connection_requires_https_and_a_public_host(monkeypatch):
    monkeypatch.delenv("SENTRY_ALLOW_PRIVATE_HOSTS", raising=False)
    monkeypatch.setattr(connection_mod.socket, "getaddrinfo", _addresses("93.184.216.34"))
    with pytest.raises(SentryError, match="HTTPS"):
        normalize_base_url("http://sentry.example.com")
    for ip in ("10.0.0.5", "127.0.0.1", "169.254.169.254"):
        monkeypatch.setattr(connection_mod.socket, "getaddrinfo", _addresses(ip))
        with pytest.raises(SentryError) as error:
            normalize_base_url("https://sentry.internal")
        assert error.value.code == "sentry_host_blocked"
    # A self-hosted Sentry on a private network, opted in; loopback stays refused.
    monkeypatch.setenv("SENTRY_ALLOW_PRIVATE_HOSTS", "1")
    monkeypatch.setattr(connection_mod.socket, "getaddrinfo", _addresses("10.0.0.5"))
    assert normalize_base_url("http://sentry.lan:9000") == "http://sentry.lan:9000"
    monkeypatch.setattr(connection_mod.socket, "getaddrinfo", _addresses("127.0.0.1"))
    with pytest.raises(SentryError):
        normalize_base_url("http://sentry.lan:9000")


# --- client (T1) ----------------------------------------------------------------------------------


class Transport:
    """Recorded responses by URL prefix; records every request."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append((url, headers))
        if "/api/0/projects/" in url:  # the slug-to-id lookup that precedes every issue listing
            return 200, {}, json.dumps({"id": "42", "slug": "p"}).encode()
        for prefix, response in self.routes:
            if url.startswith(prefix):
                status, extra, body = response(url) if callable(response) else response
                return status, extra, json.dumps(body).encode()
        return 404, {}, b""


BASE = "https://sentry.io"
ISSUES = f"{BASE}/api/0/organizations/acme/issues/"


def _link(cursor, more):
    return (f'<{ISSUES}?project=pizza-api&cursor={cursor}>; rel="previous"; results="false"; cursor="x", '
            f'<{ISSUES}?project=pizza-api&cursor={cursor}>; rel="next"; results="{"true" if more else "false"}"; cursor="{cursor}"')


def test_client_pages_issues_until_results_false_with_a_bearer_token():
    pages = iter([(200, {"link": _link("0:100:0", True)}, [{"id": "1"}]),
                  (200, {"link": _link("0:200:0", False)}, [{"id": "2"}])])
    transport = Transport([(ISSUES, lambda _url: next(pages))])
    client = SentryClient(BASE, " sntrys_token ", transport=transport)
    assert [i["id"] for i in client.issues("acme", "pizza-api", since="2026-11-01T00:00:00Z")] == ["1", "2"]
    assert client.listing_complete
    assert "/api/0/projects/acme/pizza-api/" in transport.calls[0][0]  # the issues list needs the numeric id
    first_url, headers = transport.calls[1]
    assert headers["Authorization"] == "Bearer sntrys_token"
    assert "query=is%3Aunresolved+lastSeen%3A%3E2026-11-01T00%3A00%3A00Z" in first_url
    assert "project=42" in first_url and "sort=date" in first_url


def test_client_refusals_map_to_codes():
    for status, code in ((401, "sentry_credentials"), (403, "sentry_credentials"), (302, "sentry_redirect"),
                         (500, "sentry_failed")):
        client = SentryClient(BASE, "t", transport=Transport([(ISSUES, (status, {}, []))]))
        with pytest.raises(SentryError) as error:
            list(client.issues("acme", "p"))
        assert error.value.code == code
    with pytest.raises(SentryRateLimited):
        list(SentryClient(BASE, "t", transport=Transport([(ISSUES, (429, {}, []))])).issues("acme", "p"))
    with pytest.raises(SentryError):
        SentryClient(BASE, "  ")


def test_client_stops_when_the_rate_limit_is_used_up_or_paging_leaves_the_host():
    transport = Transport([(ISSUES, (200, {"link": _link("0:100:0", True), "x-sentry-rate-limit-remaining": "0"},
                                     [{"id": "1"}]))])
    client = SentryClient(BASE, "t", transport=transport)
    seen = []
    with pytest.raises(SentryRateLimited):
        for issue in client.issues("acme", "p"):
            seen.append(issue["id"])
    assert seen == ["1"] and not client.listing_complete and len(transport.calls) == 2  # project lookup + one page
    evil = '<https://evil.example/api/0/x>; rel="next"; results="true"; cursor="1"'
    client = SentryClient(BASE, "t", transport=Transport([(ISSUES, (200, {"link": evil}, [{"id": "1"}]))]))
    with pytest.raises(SentryError, match="another host"):
        list(client.issues("acme", "p"))


def test_client_reads_the_latest_event_and_a_release():
    transport = Transport([(f"{ISSUES}42/events/latest/", (200, {}, {"eventID": "e"})),
                           (f"{BASE}/api/0/organizations/acme/releases/app%40v1%2F2/", (200, {}, {"version": "app@v1/2"}))])
    client = SentryClient(BASE, "t", transport=transport)
    assert client.latest_event("acme", "42") == {"eventID": "e"}
    assert client.release("acme", "app@v1/2")["version"] == "app@v1/2"


def test_client_checks_the_host_on_every_call(monkeypatch):
    from telemetry.sentry import client as client_mod

    monkeypatch.delenv("SENTRY_ALLOW_PRIVATE_HOSTS", raising=False)
    monkeypatch.setattr(connection_mod.socket, "getaddrinfo", _addresses("127.0.0.1"))
    monkeypatch.setattr(client_mod, "build_opener", lambda *_a: pytest.fail("connected to a blocked host"))
    with pytest.raises(SentryError) as error:
        SentryClient("https://sentry.io", "t").latest_event("acme", "1")
    assert error.value.code == "sentry_host_blocked"


# --- summaries (T2) --------------------------------------------------------------------------------


def _frame(function, filename, line, in_app=True):
    return {"function": function, "filename": filename, "absPath": "/var/www/html/" + filename, "module": None,
            "lineNo": line, "colNo": None, "inApp": in_app, "package": None,
            "context": [[line, "$card->charge($secret);"]], "vars": {"$secret": "tok_live_9f8e7d"}}


def _event(frames=None, release_version=f"pizza@{SHA}", commit=SHA):
    frames = frames if frames is not None else [
        _frame("Illuminate\\Routing\\Controller::callAction", "vendor/laravel/framework/Controller.php", 54, in_app=False),
        _frame("App\\Http\\Controllers\\OrderController::store", "app/Http/Controllers/OrderController.php", 31),
        _frame("App\\Services\\PaymentService::charge", "app/Services/PaymentService.php", 77),
    ]
    return {
        "eventID": "9fac2ceed9344f2bbfdd1fdacb0ed9b1", "groupID": "42",
        "entries": [
            {"type": "exception", "data": {"values": [
                {"type": "App\\Exceptions\\CardDeclined", "value": SECRET_MESSAGE,
                 "stacktrace": {"frames": frames}}]}},
            {"type": "request", "data": {"url": "https://pizza.example/orders", "headers": [["Cookie", "session=abc"]],
                                         "data": {"card": "4242424242424242"}}},
            {"type": "breadcrumbs", "data": {"values": [{"message": "SELECT * FROM users WHERE email='jane.doe@example.com'"}]}},
        ],
        "release": {"version": release_version, "lastCommit": {"id": commit, "message": "fix"} if commit else None},
        "tags": [{"key": "environment", "value": "production"}, {"key": "user.email", "value": "jane.doe@example.com"}],
        "user": {"email": "jane.doe@example.com", "ip_address": "203.0.113.9"},
        "contexts": {"trace": {"trace_id": "b" * 32, "span_id": "c" * 16}},
    }


ISSUE = {"id": "42", "title": SECRET_MESSAGE, "culprit": "POST /orders", "count": "17", "userCount": 3,
         "firstSeen": "2026-11-20T10:00:00Z", "lastSeen": "2026-11-27T09:30:00Z",
         "permalink": "https://acme.sentry.io/issues/42/", "level": "error", "metadata": {"title": SECRET_MESSAGE}}


def test_summary_normalizes_messages():
    assert normalize_message(SECRET_MESSAGE) == "Order <num> for <email> failed: card <str> declined at <url>"
    assert normalize_message("id 3fa85f64-5717-4562-b3fc-2c963f66afa6 at 0x7ffe and deadbeef1234") == \
        "id <uuid> at <hex> and <hex>"
    assert normalize_message("Undefined index: user_id") == "Undefined index: user_id"


def test_summary_keeps_only_the_listed_fields_and_innermost_in_app_frames():
    summary = summarize(ISSUE, _event())
    assert set(summary) == {"issue_id", "exception_type", "normalized_message", "frames", "count", "first_seen",
                            "last_seen", "permalink", "release", "release_commit", "environment", "substatus", "issue_type", "duration_ms", "transaction"}
    assert summary["exception_type"] == "App\\Exceptions\\CardDeclined"
    assert [f["function"] for f in summary["frames"]] == ["App\\Services\\PaymentService::charge",
                                                          "App\\Http\\Controllers\\OrderController::store"]
    assert set(summary["frames"][0]) == {"path", "module", "function", "line"}
    assert (summary["count"], summary["release_commit"], summary["environment"]) == (17, SHA, "production")
    stored = json.dumps(summary)
    for secret in ("jane.doe@example.com", "tok_live_9f8e7d", "4242424242424242", "session=abc", "203.0.113.9",
                   "4711", "SELECT", "/var/www/html", "$card->charge"):
        assert secret not in stored


def test_summary_caps_frames_at_five():
    frames = [_frame(f"App\\F{i}::run", f"app/F{i}.php", i + 1) for i in range(9)]
    assert [f["function"] for f in summarize(ISSUE, _event(frames))["frames"]] == [f"App\\F{i}::run" for i in (8, 7, 6, 5, 4)]


# --- resolution (T3) ---------------------------------------------------------------------------------


class Registry:
    def __init__(self, rows, latest):
        self.rows, self.latest = rows, latest

    def get(self, project_id, sha):
        return self.rows.get(sha, {"state": "awaiting_source"})

    def latest_ready(self, project_id):
        return self.latest


READY = {"revision_id": "rev_" + "1" * 32, "state": "ready", "commit_sha": SHA, "source_archive_sha256": "f" * 64}
LATEST = {"revision_id": "rev_" + "2" * 32, "state": "ready", "commit_sha": "b" * 40, "source_archive_sha256": "e" * 64}


def test_resolve_release_to_the_commits_ready_revision_or_mark_it_unmatched():
    registry = Registry({SHA: READY}, LATEST)
    assert resolve_revision(registry, "pizza", "pizza@1.4.0", SHA) == (READY, False)
    assert resolve_revision(registry, "pizza", f"pizza@{SHA.upper()}", None) == (READY, False)
    assert resolve_revision(registry, "pizza", "pizza@1.4.0", "c" * 40) == (LATEST, True)
    assert resolve_revision(registry, "pizza", None, None) == (LATEST, True)
    assert resolve_revision(Registry({}, None), "pizza", None, None) == (None, True)


DEFINITIONS = [
    {"kind": "class", "fqn": "App\\Services\\PaymentService", "symbol_id": "App\\Services\\PaymentService",
     "file": "/app/snapshots/x/app/Services/PaymentService.php", "line": 1, "end_line": 120},
    {"kind": "method", "fqn": "App\\Services\\PaymentService::charge", "symbol_id": "App\\Services\\PaymentService::charge",
     "file": "/app/snapshots/x/app/Services/PaymentService.php", "line": 60, "end_line": 90},
    {"kind": "method", "fqn": "App\\Http\\Controllers\\OrderController::store",
     "symbol_id": "App\\Http\\Controllers\\OrderController::store",
     "file": "/app/snapshots/x/app/Http/Controllers/OrderController.php", "line": 20, "end_line": 40},
    {"kind": "function", "fqn": "closure", "symbol_id": "closure@app/Http/Controllers/OrderController.php:30",
     "file": "/app/snapshots/x/app/Http/Controllers/OrderController.php", "line": 29, "end_line": 33},
    {"kind": "method", "fqn": "Other\\OrderController::store", "symbol_id": "Other\\OrderController::store",
     "file": "/app/snapshots/x/packages/other/OrderController.php", "line": 1, "end_line": 100},
]


def test_resolve_frames_by_name_then_enclosing_definition_else_unresolved():
    index = SymbolIndex(DEFINITIONS)
    by_name = index.resolve({"function": "\\App\\Services\\PaymentService::charge", "path": "x.php", "line": 1})
    assert (by_name["symbol_id"], by_name["match"]) == ("App\\Services\\PaymentService::charge", "name")
    # An anonymous function: no name match; the innermost enclosing definition in the same file wins.
    closure = index.resolve({"function": "{closure}", "path": "/var/www/html/app/Http/Controllers/OrderController.php",
                             "line": 31})
    assert (closure["symbol_id"], closure["match"]) == ("closure@app/Http/Controllers/OrderController.php:30", "file_line")
    # The file name alone matches two files; it is not enough.
    assert index.resolve({"function": None, "path": "OrderController.php", "line": 30})["symbol_id"] is not None
    assert index.resolve({"function": None, "path": "lib/OrderController.php", "line": 30})["unresolved"]
    gone = index.resolve({"function": "App\\Gone::run", "path": "app/Gone.php", "line": 3})
    assert gone["unresolved"] and gone["symbol_id"] is None


# --- store and sync (T4) ---------------------------------------------------------------------------


class Fakes:
    def __init__(self, tmp_path, transport, registry=None, definitions=None):
        from runs.store import RunStore
        from telemetry.sentry.store import SentryIssueStore
        from telemetry.sentry.sync import SyncDeps

        self.vectors, self.symbols = [], []
        self.tmp_path = tmp_path
        self.deps = SyncDeps(
            connections=SentryConnectionStore(tmp_path / "sentry.sqlite"),
            issues=SentryIssueStore(tmp_path / "sentry.sqlite"),
            runs=RunStore(tmp_path / "runs.sqlite"),
            registry=registry or Registry({SHA: READY}, LATEST),
            client=lambda base, token: SentryClient(base, token, transport=transport),
            definitions=definitions or (lambda _p, _r: DEFINITIONS),
            symbol_collection=lambda _p, revision: "sym_snapshot_" + revision["revision_id"],
            write_vectors=lambda project, issues, revisions: self.vectors.append(issues) or len(issues),
            write_symbols=lambda collection, rows: self.symbols.append((collection, rows)) or len(rows),
            traces=False,  # the trace step has its own tests (tests/test_sentry_traces.py)
        )

    def connect(self, monkeypatch):
        monkeypatch.setattr(connection_mod.socket, "getaddrinfo", _addresses("93.184.216.34"))
        self.deps.connections.save("pizza", {"organization": "acme", "sentry_project": "pizza-api",
                                             "credential_id": CRED})
        # The project was connected long before the fixture issues were first seen, so they are new issues, not
        # backlog (check-in-rules spec 23); backlog tests set their own cutoff.
        from checkins.store import CheckInStore

        CheckInStore(self.tmp_path / "checkins.sqlite").start_backlog("pizza", "2026-01-01T00:00:00+00:00")


def _sentry(issues, *, more=False, events=None, issue_status=200):
    events = events or {}

    def event(url):
        issue_id = url.split("/issues/")[1].split("/")[0]
        return events.get(issue_id, (200, {}, _event()))

    return Transport([(ISSUES + "?", (issue_status, {"link": _link("0:100:0", more)}, issues)),
                      (ISSUES, event)])


def test_sync_stores_resolved_issues_vectors_symbols_and_advances_the_cursor(tmp_path, monkeypatch):
    from telemetry.sentry.sync import claim_sync, run_sync

    second = {**ISSUE, "id": "43", "count": "3", "lastSeen": "2026-11-26T08:00:00Z"}
    fakes = Fakes(tmp_path, _sentry([ISSUE, second]))
    fakes.connect(monkeypatch)
    run_id = claim_sync("pizza", fakes.deps)
    result = run_sync("pizza", "sntrys_token", run_id, fakes.deps)
    assert (result["status"], result["stored"], result["release_unmatched"]) == ("succeeded", 2, 0)
    stored = fakes.deps.issues.issues("pizza")
    assert [i["issue_id"] for i in stored] == ["42", "43"]
    assert stored[0]["symbol_id"] == "App\\Services\\PaymentService::charge"
    assert stored[0]["revision_id"] == READY["revision_id"]
    assert [i["issue_id"] for i in fakes.vectors[0]] == ["42", "43"]
    collection, rows = fakes.symbols[0]
    assert collection == "sym_snapshot_" + READY["revision_id"]
    assert rows == [{"symbol_id": "App\\Services\\PaymentService::charge", "count": 20,
                     "last_seen": "2026-11-27T09:30:00Z", "issue_ids": ["42", "43"]}]
    assert fakes.deps.issues.cursor("pizza") == "2026-11-27T09:30:00Z"
    run = fakes.deps.runs.get(run_id)
    assert (run["analysis_type"], run["status"], run["detail"]) == ("sentry_sync", "succeeded", "2 issues stored")
    assert b"jane.doe" not in (tmp_path / "sentry.sqlite").read_bytes()


def test_sync_marks_unmatched_releases_and_keeps_going_without_the_symbol_graph(tmp_path, monkeypatch):
    from telemetry.sentry.sync import claim_sync, run_sync

    def down(_project, _revision):
        raise RuntimeError("neo4j down")

    events = {"42": (200, {}, _event(release_version="pizza@9.9.9", commit="d" * 40))}
    fakes = Fakes(tmp_path, _sentry([ISSUE], events=events), definitions=down)
    fakes.connect(monkeypatch)
    result = run_sync("pizza", "t", claim_sync("pizza", fakes.deps), fakes.deps)
    issue = fakes.deps.issues.issues("pizza")[0]
    assert (result["status"], result["release_unmatched"]) == ("succeeded", 1)
    assert issue["release_unmatched"] and issue["revision_id"] == LATEST["revision_id"]
    assert issue["symbol_id"] is None and all(f["unresolved"] for f in issue["frames"])


def test_sync_skips_unreadable_events_and_keeps_the_cursor_when_paging_was_cut(tmp_path, monkeypatch):
    from telemetry.sentry.sync import claim_sync, run_sync

    events = {"42": (500, {}, {})}
    fakes = Fakes(tmp_path, _sentry([ISSUE, {**ISSUE, "id": "43"}], events=events))
    fakes.connect(monkeypatch)
    fakes.deps.issues.set_cursor("pizza", "2026-11-01T00:00:00Z")
    result = run_sync("pizza", "t", claim_sync("pizza", fakes.deps), fakes.deps)
    assert (result["stored"], result["skipped"]) == (1, 1)
    assert fakes.deps.issues.cursor("pizza") == "2026-11-27T09:30:00Z"

    fakes = Fakes(tmp_path / "rate", Transport([(ISSUES + "?", (200, {"link": _link("0:100:0", True),
                                                                        "x-sentry-rate-limit-remaining": "0"}, [ISSUE])),
                                                (ISSUES, (200, {}, _event()))]))
    fakes.connect(monkeypatch)
    fakes.deps.issues.set_cursor("pizza", "2026-11-01T00:00:00Z")
    run_id = claim_sync("pizza", fakes.deps)
    result = run_sync("pizza", "t", run_id, fakes.deps)
    assert (result["status"], result["error_code"], result["stored"]) == ("succeeded", "sentry_rate_limited", 1)
    assert fakes.deps.issues.cursor("pizza") == "2026-11-01T00:00:00Z"  # clause 19


def test_sync_fails_on_a_rejected_token_and_one_runs_per_project(tmp_path, monkeypatch):
    from runs.store import RunBusy
    from telemetry.sentry.sync import claim_sync, run_sync

    fakes = Fakes(tmp_path, _sentry([], issue_status=401))
    fakes.connect(monkeypatch)
    run_id = claim_sync("pizza", fakes.deps)
    with pytest.raises(RunBusy):
        claim_sync("pizza", fakes.deps)
    result = run_sync("pizza", "t", run_id, fakes.deps)
    assert (result["status"], result["error_code"]) == ("failed", "sentry_credentials")
    assert fakes.deps.runs.get(run_id)["status"] == "failed"
    assert fakes.deps.issues.cursor("pizza") is None
    claim_sync("pizza", fakes.deps)


def test_store_writes_symbol_properties_and_never_runtime_ones():
    from telemetry.sentry.store import _CLEAR_CYPHER, _SYMBOLS_CYPHER, write_symbol_errors

    calls = []
    graph = SimpleNamespace(structured_query=lambda cypher, param_map: calls.append((cypher, param_map)) or [{"count": 1}])
    rows = [{"symbol_id": "App\\A::b", "count": 3, "last_seen": "t", "issue_ids": ["1"]}]
    assert write_symbol_errors("sym_snapshot_x", rows, graph_store=graph) == 1
    assert calls[0] == (_CLEAR_CYPHER, {"collection": "sym_snapshot_x", "symbol_ids": ["App\\A::b"]})
    assert calls[1] == (_SYMBOLS_CYPHER, {"collection": "sym_snapshot_x", "data": rows})
    assert "runtime_" not in _SYMBOLS_CYPHER and "runtime_" not in _CLEAR_CYPHER
    def down(*_args, **_kwargs):
        raise RuntimeError("neo4j down")

    with pytest.raises(RuntimeError):
        write_symbol_errors("sym_snapshot_x", rows, graph_store=SimpleNamespace(structured_query=down))


def test_store_writes_one_sentry_exception_vector_per_issue(tmp_path):
    from telemetry.sentry.store import SentryIssueStore, point_id, write_exception_vectors

    store = SentryIssueStore(tmp_path / "sentry.sqlite")
    summary = summarize(ISSUE, _event())
    summary["frames"] = [SymbolIndex(DEFINITIONS).resolve(f) for f in summary["frames"]]
    store.upsert("pizza", summary, READY["revision_id"], False)
    store.upsert("pizza", {**summary, "count": 20}, READY["revision_id"], False)
    issues = store.issues("pizza")
    assert len(issues) == 1 and issues[0]["count"] == 20
    upserted = []
    qdrant = SimpleNamespace(collection_exists=lambda _n: True, create_collection=lambda **_k: None,
                             upsert=lambda collection_name, points, wait: upserted.extend(points))
    assert write_exception_vectors("pizza", issues, {READY["revision_id"]: READY}, qdrant=qdrant,
                                   embed=lambda texts: [[0.1, 0.2] for _ in texts]) == 1
    point = upserted[0]
    assert point.id == point_id("pizza", "42")
    assert point.payload["source"] == "sentry" and point.payload["sentry_issue_id"] == "42"
    assert point.payload["symbol_id"] == "App\\Services\\PaymentService::charge"
    assert point.payload["commit_sha"] == SHA
    assert "jane.doe" not in json.dumps(point.payload)


def test_sync_http_needs_a_connection_runs_once_and_never_stores_the_token(tmp_path, monkeypatch):
    from fastapi import HTTPException

    from telemetry.sentry import http

    fakes = Fakes(tmp_path, _sentry([ISSUE]))
    monkeypatch.setattr(http, "_deps", lambda: fakes.deps)
    with pytest.raises(HTTPException) as error:
        http.start_sync("pizza", x_sentry_token="sntrys_secret", trigger="manual", background=False)
    assert error.value.status_code == 404
    fakes.connect(monkeypatch)
    assert http.get_connection("pizza")["connection"]["organization"] == "acme"
    done = http.start_sync("pizza", x_sentry_token="sntrys_secret", trigger="scheduled", background=False)
    assert (done["status"], done["stored"]) == ("succeeded", 1)
    assert fakes.deps.runs.get(done["run_id"])["trigger"] == "scheduled"
    fakes.deps.runs.claim("busy", "sentry_sync", "pizza", limits=[("sentry:pizza", 1)])
    with pytest.raises(HTTPException) as error:
        http.start_sync("pizza", x_sentry_token="sntrys_secret", trigger="manual", background=False)
    assert error.value.status_code == 409 and error.value.detail["run_id"] == "busy"
    assert [i["issue_id"] for i in http.list_issues("pizza", revision_id=None, limit=200)["issues"]] == ["42"]
    with pytest.raises(HTTPException):
        http.list_issues("../etc", revision_id=None, limit=200)
    for path in tmp_path.iterdir():
        if path.is_file():
            assert b"sntrys_secret" not in path.read_bytes()


def test_sync_schedule_lists_connected_projects_only_by_id(tmp_path, monkeypatch):
    from telemetry.sentry import http

    fakes = Fakes(tmp_path, _sentry([]))
    monkeypatch.setattr(http, "_deps", lambda: fakes.deps)
    assert http.list_connections() == {"connections": []}
    fakes.connect(monkeypatch)
    assert http.list_connections() == {"connections": [{"project_id": "pizza", "credential_id": CRED}]}


def test_summary_keeps_the_issue_substatus(tmp_path):
    """Check-in rules tell regressed issues apart (.archcore/check-in-calendar/check-in-rules.spec.md, plan T17)."""
    import sqlite3

    from telemetry.sentry.store import SentryIssueStore

    regressed = summarize({**ISSUE, "substatus": "regressed"}, _event())
    assert regressed["substatus"] == "regressed"
    assert summarize(ISSUE, _event())["substatus"] is None
    path = tmp_path / "sentry.sqlite"
    # A store created before the column existed gains it on open.
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE sentry_issues (
            project_id TEXT NOT NULL, issue_id TEXT NOT NULL, revision_id TEXT, release_unmatched INTEGER NOT NULL,
            exception_type TEXT NOT NULL, normalized_message TEXT NOT NULL, frames_json TEXT NOT NULL,
            symbol_id TEXT, count INTEGER NOT NULL, first_seen TEXT, last_seen TEXT, permalink TEXT,
            release TEXT, environment TEXT, updated_at TEXT NOT NULL, PRIMARY KEY (project_id, issue_id))""")
    store = SentryIssueStore(path)
    store.upsert("pizza", regressed, None, False)
    assert store.issues("pizza")[0]["substatus"] == "regressed"


def test_slow_query_issue_keeps_its_longest_offending_span(tmp_path):
    from telemetry.sentry.errors import duration_ms
    from telemetry.sentry.store import SentryIssueStore

    event = {**_event(), "occurrence": {"evidenceData": {"offenderSpanIds": ["a1", "b2"]}},
             "entries": [{"type": "spans", "data": [
                 {"span_id": "a1", "start_timestamp": 10.0, "timestamp": 10.25},
                 {"span_id": "b2", "start_timestamp": 11.0, "timestamp": 12.5},
                 {"span_id": "zz", "start_timestamp": 0.0, "timestamp": 99.0}]}]}
    assert duration_ms(event) == 1500
    assert duration_ms(_event()) is None  # an error event has no offending spans
    summary = summarize({**ISSUE, "issueType": "performance_slow_db_query"}, event)
    assert summary["issue_type"] == "performance_slow_db_query" and summary["duration_ms"] == 1500
    store = SentryIssueStore(tmp_path / "s.sqlite")
    store.upsert("pizza", {**summary, "frames": []}, None, False)
    row = store.issues("pizza")[0]
    assert row["duration_ms"] == 1500 and row["issue_type"] == "performance_slow_db_query"


def test_slow_query_issue_leads_to_the_handler_of_its_request(tmp_path):
    from telemetry.sentry.errors import transaction_name
    from telemetry.sentry.spans import HandlerIndex
    from telemetry.sentry.store import SentryIssueStore
    from telemetry.sentry.sync import handler_for_transaction

    event = {**_event(), "occurrence": {"evidenceData": {"transactionName": "GET /api/orders/{id}?page=2"}}}
    assert transaction_name(event) == "GET /api/orders/{id}"
    assert transaction_name({**_event(), "tags": [{"key": "transaction", "value": "App\\Controller\\Orders::list"}]}) == "App\\Controller\\Orders::list"
    assert transaction_name(_event()) is None
    handlers = HandlerIndex([{"action": "App\\Controller\\OrderController::show", "method": "GET", "path": "/api/orders/{id}"},
                             {"action": "App\\Controller\\OrderController::create", "method": "POST", "path": "/api/orders"}])
    show = handler_for_transaction(handlers, "GET /api/orders/{id}")
    assert show and show.endswith("OrderController::show")
    assert handler_for_transaction(handlers, "/api/orders") == handler_for_transaction(handlers, "POST /api/orders")  # no method named
    assert handler_for_transaction(handlers, "App\\Controller\\OrderController::show").endswith("OrderController::show")
    assert handler_for_transaction(handlers, "app_orders") is None
    assert handler_for_transaction(handlers, "GET /nothing") is None
    store = SentryIssueStore(tmp_path / "s.sqlite")
    summary = {**summarize(ISSUE, event), "handler_symbol_id": show}
    store.upsert("pizza", {**summary, "frames": []}, None, False)
    row = store.issues("pizza")[0]
    assert row["request_name"] == "GET /api/orders/{id}" and row["handler_symbol_id"] == show


def test_symfony_default_route_names_lead_to_their_handler():
    from telemetry.sentry.spans import HandlerIndex
    from telemetry.sentry.sync import handler_for_transaction

    routes = [
        {"method": "GET", "path": "/api/tenant/session-clients", "action": "SessionClientController::index",
         "file": "src/Controller/Tenant/SessionClientController.php", "line": 40},
        {"method": "GET", "path": "/api/client/session-clients", "action": "SessionClientController::index",
         "file": "src/Controller/Client/SessionClientController.php", "line": 67},
    ]
    handlers = HandlerIndex(routes)
    tenant = "App\\Controller\\Tenant\\SessionClientController::index"
    assert handler_for_transaction(handlers, "GET app_tenant_session_client_index") == tenant
    assert handler_for_transaction(handlers, "app_tenant_session_client_index") == tenant
    assert handler_for_transaction(handlers, "app_client_session_client_index").startswith("App\\Controller\\Client\\")
    assert handler_for_transaction(handlers, "app_unknown_route") is None
    assert handler_for_transaction(handlers, "app:remove-temporary-session-clients") is None
