"""What the back end did for a failed request. Spec: .archcore/frontend-assist/back-end-evidence-for-page-problems.spec.md"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from projects.frontend import handlers
from projects.frontend import request_evidence as evidence
from projects.frontend.request_evidence import as_lines, evidence_of, handler_issues, request_evidence

AT = 1_766_500_000_000
SHOW = {"handler": "OrderController@show", "route": "GET /api/orders/{order}", "symbols": ["App\\Http\\OrderController::show"]}


def span(trace: str, route: str = "/api/orders/{id}", status: int = 500, started: int = AT + 20) -> dict:
    return {"trace_id": trace * 32, "revision_id": "rev_old", "route": route, "status_code": status, "started": started}


class Runtime:
    configured, database, table = True, "otel", "spans"

    def __init__(self, *rows, calls=(), fail=None):
        self.found, self.calls, self.fail, self.asked = list(rows), list(calls), fail, []

    def rows(self, sql, project_id, revision_id, parameters):
        self.asked.append((sql, project_id, parameters))
        if self.fail:
            raise self.fail
        return self.found

    def request_detail(self, project_id, revision_id, trace_id):
        from telemetry.runtime import _database_summary
        self.asked.append((project_id, revision_id, trace_id))
        return {"available": True, "request": {"duration_ms": 412.4, "error_type": "ErrorException"}, "truncated": False,
                "database_calls": self.calls, "database_summary": _database_summary(self.calls, 412.4)}


class Issues:
    def __init__(self, *rows):
        self.rows = list(rows)

    def issues(self, project_id, limit):
        return self.rows


def issue(kind="ErrorException", last="2026-12-01T00:00:00Z", *, frame=None, handler=None, issue_type="error", link="https://sentry.io/1", unmatched=True):
    return {"exception_type": kind, "normalized_message": "Attempt to read property <text> on null", "count": 7, "last_seen": last, "permalink": link,
            "environment": "live", "issue_type": issue_type, "release_unmatched": unmatched, "handler_symbol_id": handler, "symbol_id": None,
            "frames": [{"symbol_id": None}, {"symbol_id": frame}]}


def look(runtime, *issues, status=500, exception="ErrorException", handler=SHOW):
    return evidence_of("api", handler, status=status, at=AT, ms=400, exception=exception, runtime=runtime, issue_store=Issues(*issues))


def test_one_stored_request_is_shown_with_its_queries():
    calls = [{"span_id": str(i), "operation": "SELECT", "table_ids": ["table:mysql.clients"], "symbol_id": "App\\Order::client", "duration_ms": 2 + i,
              "shape": "select * from clients where id = ?"} for i in range(4)]
    runtime = Runtime(span("a"), span("b", route="/api/orders"), span("c", status=200), calls=calls)
    found = look(runtime)["request"]
    assert (found["trace_id"], found["matched_by"], found["queries"], found["error_type"]) == ("a" * 32, "time", 4, "ErrorException")
    assert found["slowest"] == {"operation": "SELECT", "tables": ["clients"], "issued_by": "App\\Order::client", "shape": calls[0]["shape"], "duration_ms": 5}
    assert found["repeated"][0]["count"] == 4 and found["repeated"][0]["shape"] == calls[0]["shape"]
    sql, project, parameters = runtime.asked[0]
    assert project == "api" and parameters == {"param_method": "GET", "param_since": str(AT - 1000), "param_until": str(AT + 400 + 2000)}
    assert "sentry" in sql and "RevisionId =" not in sql                       # every revision, but no imported traces
    assert runtime.asked[1] == ("api", "rev_old", "a" * 32)


def test_several_that_fit_are_candidates_and_none_is_looked_for_again():
    many = look(Runtime(*[span(mark, started=AT + 900 - 100 * index) for index, mark in enumerate("abcdef0")]))
    assert many["request"] is None and many["fits"] == 7 and "retry" not in many
    assert [item["trace_id"][0] for item in many["candidates"]] == ["0", "f", "e", "d", "c"]            # the nearest in time first
    assert all(item["duration_ms"] == 412.4 and item["queries"] == 0 for item in many["candidates"])
    lines = as_lines(many)
    assert lines[0].startswith("7 stored requests fit") and "not known which one" in lines[0] and lines[5].startswith("Possible request 5: 500 in 412 ms")
    none = look(Runtime(span("a", status=404)))
    assert none["request"] is None and none["retry"] is True and none["missing"][0] == "No stored request matches it yet."


def test_details_that_cannot_be_read_are_named():
    runtime = Runtime(span("a"))
    runtime.request_detail = lambda *_: {"available": False}
    found = look(runtime)
    assert found["request"] is None and found["candidates"] == [] and "details could not be read" in found["missing"][0] and "retry" not in found


def test_without_an_answer_on_the_page_any_status_fits():
    assert look(Runtime(span("a", status=200)), status=0)["request"]["status_code"] == 200


def test_issues_of_the_handler_the_same_error_first():
    place = "App\\Http\\OrderController::show"
    rows = [issue("LogicException", "2026-12-20T00:00:00Z", frame=place), issue(last="2026-11-01T00:00:00Z", frame=place),
            issue("Error", "2026-12-21T00:00:00Z", handler=place.upper(), issue_type="performance_slow_db_query"),
            issue("TypeError", "2026-12-22T00:00:00Z", frame="App\\Other::show"), issue("OldException", "2026-10-01T00:00:00Z", frame=place, link="javascript:alert(1)")]
    found = handler_issues(rows, [place], "\\ErrorException")
    assert [(item["type"], item["same_error"]) for item in found] == [("ErrorException", True), ("slow db query", False), ("LogicException", False)]
    assert handler_issues(rows[4:], [place], "")[0]["link"] is None and handler_issues(rows, [], "ErrorException") == []


def test_one_source_that_fails_does_not_hide_the_other():
    place = SHOW["symbols"][0]
    found = look(Runtime(fail=TimeoutError()), issue(frame=place))
    assert found["issues"] and found["missing"] == ["Runtime telemetry could not be read."]
    broken = SimpleNamespace(issues=lambda *args, **kwargs: 1 / 0)
    other = evidence_of("api", SHOW, status=500, at=AT, ms=1, runtime=Runtime(span("a")), issue_store=broken)
    assert other["request"] and other["missing"] == ["The Sentry issues could not be read."]
    unconnected = evidence_of("api", SHOW, status=500, at=AT, ms=1, runtime=SimpleNamespace(configured=False), issue_store=Issues())
    assert len(unconnected["missing"]) == 2


def test_a_request_that_worked_is_found_without_reading_sentry():
    unread = SimpleNamespace(issues=lambda *args, **kwargs: pytest.fail("Sentry was read"))
    handler = {**SHOW, "file": "app/O.php", "line": 3}
    found = evidence_of("api", handler, status=200, at=AT, ms=40, runtime=Runtime(span("a", status=200)), issue_store=unread, issues=False)
    assert (found["request"]["status_code"], found["handler"], found["file"], found["line"]) == (200, "OrderController@show", "app/O.php", 3)
    assert found["issues"] == [] and found["missing"] == []


@pytest.fixture
def back_end(monkeypatch):
    route = {"method": "GET", "path": "/api/orders/{order}", "file": "app/O.php", "line": 3, "declared": None, **{k: SHOW[k] for k in ("handler", "symbols")}}
    monkeypatch.setattr(handlers, "back_ends", lambda *_: [("api", "linked"), ("billing", "linked")])
    monkeypatch.setattr(handlers, "routes_of", lambda project, **_: {"routes": [route] if project == "api" else [
        {**route, "path": "/api/orders/a", "handler": "A@a"}, {**route, "path": "/api/orders/b", "handler": "B@b"}]})

    def ask(url="{api}/orders/{id}", **more):
        return request_evidence("web", method="GET", url=url, status=500, at=AT, ms=400, store=object(), registry=object(), source_resolver=object(),
                                cache_dir=object(), runtime=Runtime({**span("a"), "method": "GET"}), issue_store=Issues(), **more)["back_ends"]
    return ask


def test_only_the_route_that_certainly_answers_is_looked_up(back_end):
    api, billing = back_end("/api/orders/{id}")
    assert api["request"]["trace_id"] == "a" * 32 and billing == {"project_id": "billing", "missing": [
        "Which route answers it is not certain, so its stored requests are not shown."]}
    assert [row["project_id"] for row in back_end("/api/orders/{id}", only="api")] == ["api"] and back_end("/api/none") == []


def test_a_trace_id_finds_the_request_itself(back_end):
    trace = "a" * 32
    [api] = back_end("/api/orders/{id}", trace=trace)                                # `billing` cannot have it, so it is not asked
    assert (api["request"]["trace_id"], api["request"]["matched_by"], api["handler"], api["issues"]) == (trace, "trace", "OrderController@show", [])
    assert as_lines(api)[0].startswith("The stored request, found by its trace ID: 500")
    # Not stored: a request that only fits in time is another one, so none is shown, and it is looked for again.
    api, billing = back_end("/api/orders/{id}", trace="b" * 32)
    assert api["request"] is None and api["candidates"] == [] and api["retry"] and billing["retry"]


def test_a_traced_request_names_its_route_when_the_index_has_no_code_for_it():
    row = {**span("a", route="/api/new/{x}", status=200), "method": "POST"}
    assert evidence._handler_of(row, [{"method": "GET", "path": "/api/new/{x}"}])["handler"] == "POST /api/new/{x}"
    runtime = Runtime(row)
    assert evidence.request_of_trace("api", "a" * 32, at=AT, runtime=runtime)["route"] == "/api/new/{x}"
    sql, project, parameters = runtime.asked[0]
    assert project == "api" and parameters["param_trace"] == "a" * 32 and "sentry" in sql
    assert evidence.request_of_trace("api", "b" * 32, at=AT, runtime=Runtime(row)) is None


def test_what_the_model_reads_has_counts_and_shapes():
    calls = [{"span_id": "1", "operation": "SELECT", "table_ids": ["orders"], "symbol_id": None, "duration_ms": 300, "shape": "select * from orders where id = ?"}]
    lines = as_lines(look(Runtime(span("a"), calls=calls), issue(frame=SHOW["symbols"][0])))
    assert lines[0] == "The stored request, matched by route, status and time: 500 in 412 ms, 1 queries in 300 ms, error type ErrorException"
    assert "select * from orders where id = ?" in lines[1] and lines[2].startswith("Sentry: ErrorException (the same error), 7 times")
    assert as_lines({"missing": ["x"]}) == [] and evidence.route_key("api/orders/{order?}/") == evidence.route_key("/api/Orders/{id}")
