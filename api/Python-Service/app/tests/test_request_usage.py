"""When the routes behind a front end's requests were last recorded. Spec: .archcore/frontend-assist/request-handlers.spec.md"""

from __future__ import annotations

from types import SimpleNamespace

from projects.frontend.request_usage import usage_for_project

GET, ANY, NEVER = "GET /api/orders/{order}", "ANY /api/search", "DELETE /api/orders/{order}"
HANDLERS = {"back_ends": [
    {"project_id": "api", "available": True, "handlers": {"GET {api}/orders/{id}": [{"route": GET}, {"route": ANY}], "DELETE /orders/{id}": [{"route": NEVER}]}},
    {"project_id": "old", "available": False, "handlers": {}}]}


class Runtime:
    configured, database, table = True, "otel", "spans"

    def __init__(self, *rows, fail=None):
        self.found, self.fail, self.sql = rows, fail, None

    def rows(self, sql, project_id, revision_id, parameters=None):
        self.sql = sql
        if self.fail:
            raise self.fail
        return [dict(zip(("method", "route", "requests", "first", "last"), row)) for row in self.found]


def usage(runtime):
    [row] = usage_for_project("web", runtime=runtime, handlers=HANDLERS, hours=168)["back_ends"]
    return row


def test_each_route_has_its_requests_and_the_last_time():
    # ClickHouse gives 64-bit numbers as text.
    runtime = Runtime(("GET", "/api/orders/{id}", "3", "100", "900"), ("GET", "api/orders/{id}/", "1", "50", "950"),
                      ("GET", "/api/search", "2", "200", "300"), ("POST", "/api/search", "5", "210", "400"), ("GET", "/api/other", "9", "10", "20"))
    row = usage(runtime)
    assert row["routes"] == {GET: {"requests": 4, "last": 950}, ANY: {"requests": 7, "last": 400}, NEVER: {"requests": 0, "last": None}}
    assert (row["available"], row["since"], row["window_hours"]) == (True, 10, 168)
    assert "sentry" in runtime.sql and "168 HOUR" in runtime.sql and "RevisionId" not in runtime.sql


def test_nothing_recorded_is_not_never_used():
    for runtime, words in ((Runtime(), "no recorded request"), (Runtime(fail=TimeoutError()), "could not be read"),
                           (SimpleNamespace(configured=False), "not connected")):
        row = usage(runtime)
        assert row["available"] is False and words in row["reason"] and row["routes"] == {}
