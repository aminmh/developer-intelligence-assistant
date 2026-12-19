"""Browser screen views read from runtime spans."""

from __future__ import annotations

import pytest

from pathlib import Path

from telemetry.browser import TEST_ROUTE, screen_comparison, screen_setup, screen_view, screen_views, verify_test_views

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
    assert result["slow_interactions"] == [{"timestamp": "t1", "duration_ms": 240.0, "type": None, "input_delay_ms": None,
                                            "processing_ms": None, "presentation_ms": None}]
    assert result["measures"] == [] and result["attribution"]["first_party_script_ms"] is None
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


R1, R2 = "rev_" + "1" * 32, "rev_" + "2" * 32


def test_screens_rank_by_poor_views_and_list_revisions_and_devices():
    runtime = Runtime([
        [page(A, "Orders", 900, device="mobile", compared_revision_id=R2, frontend_revision=1),
         page(B, "Cart", 4500, device="desktop", compared_revision_id=R2, frontend_revision=1, timestamp="2026-11-14 10:05:00"),
         page("c" * 32, "Orders", 1000, inp_ms=600, compared_revision_id=R1, frontend_revision=1),
         page("d" * 32, "Orders", 4100, device="tablet", compared_revision_id="rev_bad")],
        [], [],
    ])
    result = screen_views("shop", runtime=runtime)
    orders, cart = result["screens"]
    # Cart was viewed last, but Orders gave more people a poor experience, so it comes first.
    assert (orders["route"], orders["poor_views"], orders["poor_share"]) == ("Orders", 2, 0.667)
    assert cart["poor_views"] == 1 and cart["poor_share"] == 1.0
    assert orders["devices"] == {"mobile": 1, "desktop": 0, "unknown": 2}
    assert [view["poor"] for view in result["views"]] == [False, True, True, True]
    assert result["revisions"] == [{"revision_id": R2, "views": 2, "latest": "2026-11-14 10:00:00", "frontend": True},
                                   {"revision_id": R1, "views": 1, "latest": "2026-11-14 10:00:00", "frontend": True}]
    assert "browser.frontend.revision_id" in runtime.queries[0][0]


def test_one_view_reports_phases_measures_and_attribution():
    runtime = Runtime([
        [{"name": "browser.page", "span_id": "1" * 16, "route": "Orders", "duration_ms": 4000.0, "lcp_ms": 900, "inp_ms": 320, "cls": 0.02,
          "fcp_ms": 600, "ttfb_ms": 120, "device": "mobile", "connection": "wifi", "third_party_resources": "4",
          "third_party_resource_ms": "900", "first_party_script_ms": None, "third_party_script_ms": "", "timestamp": "t0"},
         {"name": "browser.interaction", "timestamp": "t1", "duration_ms": 320.0, "interaction_type": "pointer",
          "input_delay_ms": 40, "processing_ms": 230, "presentation_ms": 50},
         {"name": "browser.measure", "timestamp": "t2", "duration_ms": 180.0, "measure_name": "app:grid.render"},
         {"name": "browser.measure", "timestamp": "t3", "duration_ms": 5.0, "measure_name": ""}],
        [],
    ])
    result = screen_view("shop", A, runtime=runtime)
    assert (result["view"]["fcp_ms"], result["view"]["device"], result["view"]["connection"]) == (600, "mobile", None)
    assert result["attribution"] == {"third_party_resources": 4, "third_party_resource_ms": 900,
                                     "first_party_script_ms": None, "third_party_script_ms": None}
    assert result["slow_interactions"][0] == {"timestamp": "t1", "duration_ms": 320.0, "type": "pointer",
                                              "input_delay_ms": 40, "processing_ms": 230, "presentation_ms": 50}
    assert result["measures"] == [{"timestamp": "t2", "name": "app:grid.render", "duration_ms": 180.0}]
    assert "'browser.measure'" in runtime.queries[0][0]


def screen_row(revision, route, views, lcp=None, inp=None, cls=None, n=None):
    n = views if n is None else n
    return {"revision_id": revision, "route": route, "views": str(views),
            "lcp_n": str(n if lcp is not None else 0), "lcp_p75": lcp or 0.0,
            "inp_n": str(n if inp is not None else 0), "inp_p75": inp or 0.0,
            "cls_n": str(n if cls is not None else 0), "cls_p75": cls or 0.0}


def test_comparison_gives_verdicts_only_with_enough_views_and_a_real_change():
    runtime = Runtime([
        [screen_row(R1, "Orders", 40, lcp=2000.0, inp=180.0, cls=0.05), screen_row(R2, "Orders", 50, lcp=2600.0, inp=150.0, cls=0.055),
         screen_row(R1, "Cart", 5, lcp=1000.0), screen_row(R2, "Cart", 30, lcp=3000.0), screen_row(R2, "New", 25, lcp=900.0),
         screen_row("rev_" + "9" * 32, "Orders", 99, lcp=1.0)],
        [{"revision_id": R1, "route": "Orders", "name": "app:grid.render", "n": "30", "p75": 900.0},
         {"revision_id": R2, "route": "Orders", "name": "app:grid.render", "n": "30", "p75": 120.0},
         {"revision_id": R2, "route": "Orders", "name": "app:new", "n": "30", "p75": 10.0}],
    ])
    result = screen_comparison("shop", R1, R2, runtime=runtime)
    orders = next(item for item in result["screens"] if item["route"] == "Orders")
    assert (orders["base_views"], orders["head_views"]) == (40, 50)
    assert orders["metrics"]["lcp_ms"]["verdict"] == "regressed" and orders["metrics"]["lcp_ms"]["change_pct"] == 30.0
    assert orders["metrics"]["inp_ms"]["verdict"] == "improved"       # -30 ms and -16.7%
    assert orders["metrics"]["cls"]["verdict"] == "unchanged"         # +0.005 is below the 0.01 minimum
    cart = next(item for item in result["screens"] if item["route"] == "Cart")
    assert cart["metrics"]["lcp_ms"]["verdict"] == "too_few"          # 5 base views
    assert next(item for item in result["screens"] if item["route"] == "New")["metrics"]["lcp_ms"]["verdict"] == "too_few"
    assert result["screens"][0]["route"] == "Orders"                  # screens with regressions come first
    grid = next(item for item in result["measures"] if item["name"] == "app:grid.render")
    assert (grid["verdict"], grid["change_pct"]) == ("improved", -86.7)
    assert next(item for item in result["measures"] if item["name"] == "app:new")["verdict"] == "too_few"
    assert (result["regressions"], result["improvements"]) == (1, 2)
    # The same views as the Live list: relayed by the project or naming it as their front end, without setup test views.
    assert all(f"IN ('{R1}', '{R2}')" in sql and "SpanAttributes['browser.frontend.project_id'] = {project_id:String}" in sql
               and TEST_ROUTE in sql for sql, _ in runtime.queries)


def test_comparison_rejects_bad_revisions_and_reports_unavailable():
    for base, head in ((R1, R1), (R1, "rev_x"), ("'; DROP", R2)):
        with pytest.raises(ValueError):
            screen_comparison("shop", base, head, runtime=Runtime([]))
    assert screen_comparison("shop", R1, R2, runtime=Runtime([OSError("down")]))["available"] is False
    assert screen_comparison("shop", R1, R2, runtime=type("Off", (), {"configured": False})())["available"] is False


def test_collector_keeps_profiling_attributes_and_checks_their_shape():
    # api/Python-Service/app/tests -> api/telemetry-dev; inside the API container the tree above /app is not there.
    parents = Path(__file__).resolve().parents
    config = parents[3] / "telemetry-dev" / "collector-runtime.yaml" if len(parents) > 3 else None
    if config is None or not config.exists():
        pytest.skip("collector config is not mounted in this container")
    text = config.read_text()
    for attribute in ("browser.vital.fcp_ms", "browser.vital.ttfb_ms", "browser.device.class", "browser.connection.type",
                      "browser.resources.third_party_count", "browser.script.third_party_ms", "browser.interaction.type",
                      "browser.interaction.processing_ms", "browser.measure.name"):
        assert f'"{attribute}"' in text
    for checked in ("browser.device.class", "browser.connection.type", "browser.interaction.type", "browser.measure.name"):
        assert f'delete_key(attributes, "{checked}")' in text
    assert "browser\\\\.measure)$" in text
