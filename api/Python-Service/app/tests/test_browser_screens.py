"""Browser screen views read from runtime spans."""

from __future__ import annotations

import pytest

from telemetry.browser import TEST_ROUTE, screen_setup, screen_view, screen_views, verify_test_views

A, B = "a" * 32, "b" * 32


class Runtime:
    configured, database, table, window_hours = True, "otel", "otel_spans_full", 24

    def __init__(self, answers):
        self.answers, self.queries = list(answers), []

    def rows(self, sql, project_id, revision_id, extra=None):
        self.queries.append((sql, project_id))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def page(trace, route, lcp, **extra):
    return {"trace_id": trace, "span_id": "1" * 16, "timestamp": "2026-11-14 10:00:00", "revision_id": "rev_x", "route": route,
            "duration_ms": 4000.0, "lcp_ms": lcp, "inp_ms": None, "cls": 0.01, "frontend_project_id": "", **extra}


def test_views_join_children_and_requests_and_summarise_screens():
    runtime = Runtime([
        [page(A, "Orders", 900), page(B, "Orders", 2100), page("c" * 32, "Cart", None), {"trace_id": "bad", "span_id": "x"}],
        [{"trace_id": A, "errors": 2, "slow_interactions": 1}],
        [{"view": A, "requests": 3, "request_ms": 120.44, "failed": 1}],
    ])
    result = screen_views("shop", runtime=runtime)
    assert result["available"] and len(result["views"]) == 3
    first = result["views"][0]
    assert (first["errors"], first["slow_interactions"], first["requests"], first["failed_requests"], first["request_ms"]) == (2, 1, 3, 1, 120.4)
    assert result["views"][1]["requests"] == 0 and result["views"][1]["errors"] == 0
    orders, cart = result["screens"]
    assert (orders["route"], orders["views"], orders["lcp_p75_ms"], orders["errors"], orders["requests_per_view"]) == ("Orders", 2, 2100.0, 2, 1.5)
    assert cart["lcp_p75_ms"] is None
    # Every query is scoped to the project and to eligible spans; IDs in SQL are the validated ones only.
    assert all(project == "shop" for _sql, project in runtime.queries)
    assert all("(ProjectId = {project_id:String} OR SpanAttributes['browser.frontend.project_id'] = {project_id:String}) "
               "AND Eligible" in sql for sql, _project in runtime.queries[:2])
    assert "ProjectId IN ('shop') AND Eligible" in runtime.queries[2][0]
    assert f"'{A}', '{B}'" in runtime.queries[1][0] and "bad" not in runtime.queries[1][0]
    assert "SpanKind = 'Server'" in runtime.queries[2][0] and "indexer.browser.trace_id" in runtime.queries[2][0]


def test_views_report_unavailable_states():
    assert screen_views("shop", runtime=Runtime([[]]))["views"] == []
    broken = screen_views("shop", runtime=Runtime([OSError("down")]))
    assert broken["available"] is False and broken["views"] == []
    assert screen_views("shop", runtime=type("Off", (), {"configured": False})())["available"] is False


def test_one_view_lists_its_errors_interactions_and_requests():
    runtime = Runtime([
        [{"name": "browser.page", "span_id": "1" * 16, "route": "Orders", "duration_ms": 4000.0, "lcp_ms": 900, "inp_ms": 240, "cls": 0.02,
          "timestamp": "t0", "revision_id": "rev_x"},
         {"name": "browser.interaction", "timestamp": "t1", "duration_ms": 240.0},
         {"name": "browser.error", "timestamp": "t2", "error_type": "TypeError"}],
        [{"trace_id": B, "method": "GET", "route": "/api/orders", "status_code": 200, "duration_ms": 35.0, "span_status": "Unset", "revision_id": "rev_x"},
         {"trace_id": "C" * 32, "method": "POST", "route": "/api/orders", "status_code": 500, "duration_ms": 80.0, "span_status": "Error"},
         {"trace_id": "not-a-trace", "method": "GET"}],
    ])
    result = screen_view("shop", A.upper(), runtime=runtime)
    assert result["view"]["route"] == "Orders" and result["view"]["lcp_ms"] == 900
    assert result["errors"] == [{"timestamp": "t2", "error_type": "TypeError"}]
    assert result["slow_interactions"] == [{"timestamp": "t1", "duration_ms": 240.0}]
    assert [(r["trace_id"], r["failed"]) for r in result["requests"]] == [(B, False), ("c" * 32, True)]
    assert f"TraceId = '{A}'" in runtime.queries[0][0]

    assert screen_view("shop", A, runtime=Runtime([[], []]))["available"] is False
    with pytest.raises(ValueError):
        screen_view("shop", "'; DROP TABLE x; --", runtime=Runtime([]))


def test_fcp_and_ttfb():
    """frontend-tests-and-vitals clause 7 and F2: FCP and TTFB per view, p75 per screen, null when missing."""
    runtime = Runtime([
        [page(A, "Orders", 900, fcp_ms=600, ttfb_ms=120), page(B, "Orders", 2100, fcp_ms=1900, ttfb_ms=None),
         page("c" * 32, "Cart", None)],
        [], [],
    ])
    result = screen_views("shop", runtime=runtime)
    assert [(v["fcp_ms"], v["ttfb_ms"]) for v in result["views"]] == [(600, 120), (1900, None), (None, None)]
    orders, cart = result["screens"]
    assert (orders["fcp_p75_ms"], orders["ttfb_p75_ms"]) == (1900.0, 120.0)
    assert (cart["fcp_p75_ms"], cart["ttfb_p75_ms"]) == (None, None)
    assert "browser.vital.fcp_ms" in runtime.queries[0][0] and "browser.vital.ttfb_ms" in runtime.queries[0][0]

    one = screen_view("shop", A, runtime=Runtime([[{"name": "browser.page", "span_id": "1" * 16, "route": "Orders",
                                                     "fcp_ms": 600, "ttfb_ms": 120}], []]))
    assert (one["view"]["fcp_ms"], one["view"]["ttfb_ms"]) == (600, 120)



def test_views_of_a_front_end_project_come_from_the_back_end_that_relays_them():
    """A front end indexed as its own project: its views carry ProjectId of the back end that relayed them and
    browser.frontend.project_id of the front end. They are found under the front end, with their back-end project,
    and their requests are read from that back end."""
    runtime = Runtime([
        [page(A, "/orders/:id", 900, backend_project_id="shop-api", frontend_project_id="shop-web")],
        [], [{"view": A, "requests": 2, "request_ms": 40.0, "failed": 0}],
    ])
    result = screen_views("shop-web", runtime=runtime)
    assert result["views"][0]["backend_project_id"] == "shop-api" and result["views"][0]["requests"] == 2
    page_sql, child_sql, request_sql = (sql for sql, _project in runtime.queries)
    for sql in (page_sql, child_sql):
        assert "SpanAttributes['browser.frontend.project_id'] = {project_id:String}" in sql
    assert "ProjectId IN ('shop-api')" in request_sql and "{project_id:String}" not in request_sql

    one = Runtime([
        [{"name": "browser.page", "span_id": "1" * 16, "route": "/orders/:id", "backend_project_id": "shop-api"}],
        [{"trace_id": B, "method": "GET", "route": "/api/orders/{id}", "status_code": 200, "duration_ms": 30.0}],
    ])
    detail = screen_view("shop-web", A, runtime=one)
    assert detail["view"]["backend_project_id"] == "shop-api" and len(detail["requests"]) == 1
    assert "ProjectId = 'shop-api'" in one.queries[1][0]
    # A back-end project ID that is not a valid identity never reaches SQL.
    bad = Runtime([[page(A, "/x", 1, backend_project_id="x'; DROP")], [], []])
    assert screen_views("shop-web", runtime=bad)["views"][0]["requests"] == 0 and len(bad.queries) == 2


def test_setup_status_says_what_arrives_and_what_is_missing():
    from telemetry.browser import screen_setup

    runtime = Runtime([[
        {"backend_project_id": "shop-api", "frontend_project_id": "shop-web", "views": 5, "named": 3, "with_fcp": 0,
         "last_seen": "2026-12-09 10:00:00"},
        {"backend_project_id": "shop-web", "frontend_project_id": "", "views": 2, "named": 2, "with_fcp": 2,
         "last_seen": "2026-12-09 11:00:00"},
        {"backend_project_id": "shop-api", "frontend_project_id": "", "views": 7, "named": 7, "with_fcp": 7,
         "last_seen": "2026-12-09 12:00:00"},
        {"backend_project_id": "x'; DROP", "frontend_project_id": "", "views": 1, "named": 1, "with_fcp": 1, "last_seen": "t"},
    ]])
    status = screen_setup("shop-web", runtime=runtime)
    assert status["available"] and status["window_hours"] == 24
    assert (status["views"], status["named"], status["with_fcp"], status["last_seen"]) == (7, 5, 2, "2026-12-09 11:00:00")
    # Back ends sending views without naming a front end: the usual missing INDEXER_OTEL_BROWSER_PROJECT_ID.
    assert status["untagged"] == [{"backend_project_id": "shop-api", "views": 7, "last_seen": "2026-12-09 12:00:00"}]
    sql = runtime.queries[0][0]
    assert "SpanName = 'browser.page'" in sql and "GROUP BY" in sql and "Eligible" in sql

    assert screen_setup("shop-web", runtime=Runtime([OSError("down")]))["available"] is False
    assert screen_setup("shop-web", runtime=type("Off", (), {"configured": False})())["available"] is False


def test_setup_test_views_are_kept_out_of_live_and_read_back_for_the_verifier():
    runtime = Runtime([[]])
    screen_views("shop", runtime=runtime)
    assert f"SpanAttributes['browser.route'] != '{TEST_ROUTE}'" in runtime.queries[0][0]

    runtime = Runtime([[{"trace_id": A, "backend_project_id": "api", "frontend_project_id": "web", "frontend_revision_id": "rev_x"}]])
    result = verify_test_views("web", A, B, runtime=runtime)
    assert (result["stored"], result["frontend_project_id"], result["backend_project_id"], result["control_stored"]) == (True, "web", "api", False)
    assert TEST_ROUTE in runtime.queries[0][0] and f"'{A}', '{B}'" in runtime.queries[0][0]

    nothing = verify_test_views("web", A, runtime=Runtime([[]]))
    assert nothing["stored"] is False and nothing["frontend_project_id"] is None
    # IDs reach SQL only after a pattern check; anything else is refused without a query.
    refused = Runtime([])
    assert verify_test_views("web", "1' OR 1=1 --", runtime=refused)["available"] is False and not refused.queries
    assert verify_test_views("web", A, runtime=Runtime([RuntimeError("down")]))["available"] is False


def test_screens_are_listed_by_their_latest_view():
    runtime = Runtime([
        [page(A, "Cart", 900, timestamp="2026-11-14 10:05:00"), page(B, "Orders", 900, timestamp="2026-11-14 10:04:00"),
         page("c" * 32, "Orders", 900, timestamp="2026-11-14 10:01:00"), page("d" * 32, "Orders", 900, timestamp="2026-11-14 10:00:00")],
        [], [],
    ])
    screens = screen_views("shop", runtime=runtime)["screens"]
    assert [(screen["route"], screen["last_view"]) for screen in screens] == [("Cart", "2026-11-14 10:05:00"), ("Orders", "2026-11-14 10:04:00")]


def _server(ts, ms=20.0, status=200, **extra):
    return {"timestamp": ts, "duration_ms": ms, "status_code": status, "span_status": "Unset", **extra}


def test_a_view_without_linked_requests_gets_the_requests_that_arrived_while_it_was_open():
    runtime = Runtime([
        [page(A, "Orders", 900, timestamp="2026-11-14 10:00:10.000", duration_ms=5000.0),
         page(B, "Cart", 900, timestamp="2026-11-14 10:00:20.000", duration_ms=2000.0),
         page("c" * 32, "Home", 900, timestamp="2026-11-14 10:00:30.000", duration_ms=1000.0)],
        [],
        [{"view": "c" * 32, "requests": 1, "request_ms": 12.0, "failed": 0}],      # Home is linked by trace ID
        [_server("2026-11-14 10:00:09.800"), _server("2026-11-14 10:00:12.5", ms=30.0, status=500),
         _server("2026-11-14 10:00:15.4"),                                                 # after Orders ended (10:00:15.0), before Cart
         _server("2026-11-14 10:00:21.9", ms=50.0), _server("2026-11-14 10:00:40.0")],
    ])
    result = screen_views("shop", runtime=runtime)
    by_route = {v["route"]: v for v in result["views"]}
    assert (by_route["Orders"]["requests"], by_route["Orders"]["failed_requests"], by_route["Orders"]["requests_match"]) == (2, 1, "time")
    assert (by_route["Cart"]["requests"], by_route["Cart"]["request_ms"], by_route["Cart"]["requests_match"]) == (1, 50.0, "time")
    assert (by_route["Home"]["requests"], by_route["Home"]["requests_match"]) == (1, "trace")
    sql = runtime.queries[3][0]
    assert "indexer.browser.trace_id'] = ''" in sql and "NOT LIKE '/_indexer%'" in sql and "ProjectId IN ('shop')" in sql


def test_time_matching_is_skipped_when_every_view_is_linked_and_never_breaks_the_list():
    linked = Runtime([[page(A, "Orders", 900)], [], [{"view": A, "requests": 1, "request_ms": 5.0, "failed": 0}]])
    assert len(screen_views("shop", runtime=linked).get("views")) == 1 and len(linked.queries) == 3
    broken = Runtime([[page(A, "Orders", 900)], [], [], OSError("down")])
    result = screen_views("shop", runtime=broken)
    assert result["available"] and result["views"][0]["requests"] == 0 and result["views"][0]["requests_match"] is None


def test_one_view_falls_back_to_requests_in_its_time_window():
    runtime = Runtime([
        [{"name": "browser.page", "span_id": "1" * 16, "route": "Orders", "duration_ms": 4000.0, "timestamp": "2026-11-14 10:00:10.250",
          "backend_project_id": "shop"}],
        [],
        [{"trace_id": "d" * 32, "method": "GET", "route": "/api/orders", "status_code": 200, "duration_ms": 35.0, "span_status": "Unset"}],
    ])
    result = screen_view("shop", A, runtime=runtime)
    assert result["requests_match"] == "time" and [r["route"] for r in result["requests"]] == ["/api/orders"]
    sql = runtime.queries[2][0]
    assert "toDateTime64('2026-11-14 10:00:10.250', 3)" in sql and "toIntervalMillisecond(4000)" in sql
    assert "indexer.browser.trace_id'] = ''" in sql
    # A timestamp that is not a plain ClickHouse stamp never reaches SQL.
    odd = Runtime([[{"name": "browser.page", "span_id": "1" * 16, "route": "Orders", "timestamp": "x'); --", "backend_project_id": "shop"}], []])
    assert screen_view("shop", A, runtime=odd)["requests_match"] is None and len(odd.queries) == 2
