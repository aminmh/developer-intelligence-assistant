"""Live target evidence, plan Phase 1: targets, start validation, orchestration, limits and provenance.

Contract: @.archcore/code-quality/live-target-evidence.spec.md. Every test talks to a stub sender; nothing
here opens a socket.
"""
import io
import json
import threading
import zipfile

import pytest
from fastapi import HTTPException

import code_quality.http as quality_http
import code_quality.live as live
import code_quality.performance as performance
import runs.store as run_store
from code_quality.performance import PerformanceBusy, PerformanceError, PerformanceStore, validate_target

PROJECT = "pizza"
REVISION = "rev_" + "a" * 32


@pytest.fixture(autouse=True)
def developer_mode(monkeypatch):
    monkeypatch.setenv("APP_DEPLOYMENT_MODE", "developer")
    monkeypatch.setattr(performance, "_validate_resolved_target", lambda _origin: None)


def _target(**overrides):
    return {"name": "local", "origin": "http://localhost:8080", "auth_mode": "public", **overrides}


def _saved(tmp_path, user="alice", **overrides):
    store = PerformanceStore(tmp_path / "quality.sqlite")
    return store, store.save_target(user, PROJECT, {**_target(), **overrides})


class Stub:
    """A target that answers every request with ``status``; records what it was sent."""

    def __init__(self, status=200, headers=None, body=b"ok"):
        self.status, self.headers, self.body = status, headers or [("content-type", "text/html")], body
        self.sent = []

    def __call__(self, origin, pinned, method, path, headers):
        self.sent.append({"origin": origin, "method": method, "path": path, "headers": dict(headers)})
        if self.status is None:
            return {"status": None, "headers": [], "body": b"", "truncated": False, "error": "ConnectionRefusedError: refused",
                    "elapsed_ms": None}
        return {"status": self.status, "headers": self.headers, "body": self.body, "truncated": False, "error": None,
                "elapsed_ms": 3.0}


class Clock:
    def __init__(self):
        self.now = 0.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(round(seconds, 3))
        self.now += seconds


def _plan(**overrides):
    return {"target_id": "t1", "name": "local", "origin": "http://host.docker.internal:8080", "pinned": None, "level": 1,
            "disposable": False, "reset_path": None, "auth_mode": "public", "auth": {"mode": "public"}, "thresholds": {},
            "workload": {"executor": "constant_vus", "virtual_users": 1}, "browser_hosts": [], "browser_pages": [],
            "run_id": "6f1c7d0e-0000-4000-8000-000000000001", **overrides}


# ----- saved targets (plan task 3) ---------------------------------------------------------------------

def test_targets_keep_the_disposable_mark_reset_path_extra_hosts_pages_and_budgets():
    config = validate_target(_target(disposable=True, reset_path="/_test/reset", browser_hosts=["CDN.example.com", "fonts.example.com:443"],
                                     browser_pages=["/", "/menu"], thresholds={"p95_ms": 400, "error_rate": 0.02,
                                                                                 "lcp_ms": 2500, "tbt_ms": 200, "cls": 0.1}))
    assert (config["disposable"], config["reset_path"]) == (True, "/_test/reset")
    assert config["browser_hosts"] == ["cdn.example.com", "fonts.example.com:443"]
    assert config["browser_pages"] == ["/", "/menu"]
    assert config["thresholds"] == {"p95_ms": 400, "error_rate": 0.02, "lcp_ms": 2500, "tbt_ms": 200, "cls": 0.1}


def test_a_reset_path_needs_the_disposable_mark_and_hosts_and_pages_are_validated():
    assert validate_target(_target(reset_path="/_test/reset"))["reset_path"] is None
    assert validate_target(_target(disposable="yes"))["disposable"] is False  # only a real true marks a target
    for bad in (["https://cdn.example.com"], ["cdn.example.com/path"], ["a..b"], ["x"] * 21):
        with pytest.raises(PerformanceError):
            validate_target(_target(browser_hosts=bad))
    with pytest.raises(PerformanceError):
        validate_target(_target(browser_pages=["//evil.example.com"]))
    with pytest.raises(PerformanceError):
        validate_target(_target(thresholds={"cls": 11}))


def test_the_ownership_statement_is_recorded_by_the_store_and_lapses_with_the_origin(tmp_path):
    store, target = _saved(tmp_path, ownership={"recorded_by": "mallory", "recorded_at": "2020-01-01", "origin": "http://x"})
    assert target["ownership"] is None  # never taken from the payload

    stated = store.save_target("alice", PROJECT, {**_target(), "target_id": target["target_id"], "ownership_statement": True})
    assert stated["ownership"]["recorded_by"] == "alice" and stated["ownership"]["recorded_at"]
    assert performance.ownership_statement(stated) is not None

    kept = store.save_target("alice", PROJECT, {**_target(virtual_users=3), "target_id": target["target_id"]})
    assert kept["ownership"] == stated["ownership"]

    moved = store.save_target("alice", PROJECT, {**_target(origin="http://localhost:9090"), "target_id": target["target_id"]})
    assert moved["ownership"] is None

    withdrawn = store.save_target("alice", PROJECT, {**_target(), "target_id": target["target_id"], "ownership_statement": True})
    withdrawn = store.save_target("alice", PROJECT, {**_target(), "target_id": target["target_id"], "ownership_statement": False})
    assert withdrawn["ownership"] is None


def test_targets_saved_before_live_checks_read_with_safe_defaults(tmp_path):
    store = PerformanceStore(tmp_path / "quality.sqlite")
    target = store.save_target("alice", PROJECT, _target())
    with store._connect() as db:  # an older row has none of the new keys
        config = json.loads(db.execute("SELECT config_json FROM performance_targets").fetchone()[0])
        for key in ("disposable", "reset_path", "browser_hosts", "browser_pages", "ownership"):
            config.pop(key, None)
        db.execute("UPDATE performance_targets SET config_json=?", (json.dumps(config),))
    loaded = store.get_target("alice", PROJECT, target["target_id"])
    assert (loaded["disposable"], loaded["reset_path"], loaded["browser_hosts"], loaded["ownership"]) == (False, None, [], None)


# ----- start validation (plan task 4; spec clauses 1-4, failure clauses 1-2) --------------------------

def test_a_live_start_needs_an_ownership_statement(tmp_path):
    _, target = _saved(tmp_path)
    with pytest.raises(live.LiveError, match="own or are authorized"):
        live.prepare(target, 1)


def test_level_two_needs_a_disposable_target(tmp_path):
    store, target = _saved(tmp_path, ownership_statement=True)
    with pytest.raises(live.LiveError, match="disposable"):
        live.prepare(target, 2)
    disposable = store.save_target("alice", PROJECT, {**_target(disposable=True), "target_id": target["target_id"],
                                                     "ownership_statement": True})
    assert live.prepare(disposable, 2)["level"] == 2


def test_levels_unknown_targets_and_unassigned_targets_are_refused(tmp_path):
    _, target = _saved(tmp_path, ownership_statement=True)
    assert live.prepare(target, None)["level"] == live.DEFAULT_LEVEL
    for bad in (3, "-1", True, 1.5, "two"):
        with pytest.raises(live.LiveError):
            live.prepare(target, bad)
    with pytest.raises(LookupError):
        live.prepare(None, 1)
    with pytest.raises(live.LiveError, match="Save this target"):
        live.prepare({**target, "unassigned": True}, 1)


def test_origin_validation_and_credentials_follow_the_benchmark_rules(tmp_path, monkeypatch):
    _, target = _saved(tmp_path, ownership_statement=True)
    monkeypatch.setenv("APP_DEPLOYMENT_MODE", "production")
    with pytest.raises(live.LiveError, match="Developer Mode"):
        live.prepare(target, 1)
    monkeypatch.setenv("APP_DEPLOYMENT_MODE", "developer")
    bearer = {**target, "auth_mode": "bearer"}
    with pytest.raises(live.LiveError, match="Bearer token"):
        live.prepare(bearer, 1)
    plan = live.prepare(bearer, 1, bearer_token="secret-token")
    assert plan["auth"]["token"] == "secret-token"
    assert "secret-token" not in json.dumps(live.provenance(plan, None, outcome="not_run", reason=None))


def test_the_api_refuses_live_checks_outside_background_runs_and_maps_errors(tmp_path, monkeypatch):
    store, target = _saved(tmp_path)
    monkeypatch.setattr(quality_http, "PerformanceStore", lambda: store)
    with pytest.raises(HTTPException) as error:
        quality_http._live_plan("alice", PROJECT, {"target_id": target["target_id"], "level": 1}, False)
    assert error.value.status_code == 422 and "background" in error.value.detail
    with pytest.raises(HTTPException) as error:
        quality_http._live_plan("alice", PROJECT, {"target_id": target["target_id"], "level": 1}, True)
    assert error.value.status_code == 422 and "authorized" in error.value.detail
    with pytest.raises(HTTPException) as error:
        quality_http._live_plan("bob", PROJECT, {"target_id": target["target_id"], "level": 1}, True)
    assert error.value.status_code == 404  # another user's target is not found
    assert quality_http._live_plan("alice", PROJECT, None, True) is None


# ----- one active run per user (clause 5) -------------------------------------------------------------

@pytest.fixture
def runs(tmp_path, monkeypatch):
    store = run_store.RunStore(tmp_path / "runs.sqlite")
    monkeypatch.setattr(run_store, "default_store", lambda: store)
    return store


def _wait(store, run_id):
    for _ in range(200):
        run = store.get(run_id)
        if run["status"] not in ("queued", "running"):
            return run
        threading.Event().wait(0.02)
    raise AssertionError("the run did not finish")


def test_a_live_assessment_and_a_benchmark_of_one_user_exclude_each_other(runs, tmp_path, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(quality_http, "_assess_locked", lambda *args, **kwargs: release.wait(5) and {"report_id": "r"})
    benchmarks = PerformanceStore(tmp_path / "quality.sqlite")
    benchmarks.run_store = runs

    started = quality_http._start_background_assessment(PROJECT, REVISION, "alice", "args", live_plan=_plan())
    assert started["live_run_id"] == _plan()["run_id"]
    with pytest.raises(PerformanceBusy) as busy:
        benchmarks.claim_run("alice", PROJECT, "t1", 60, {})
    assert busy.value.active_run_id == started["run_id"] and "live checks" in str(busy.value)
    benchmarks.claim_run("bob", PROJECT, "t2", 60, {})  # another user may benchmark
    quality_http._start_background_assessment(PROJECT, "rev_" + "c" * 32, "alice", "args")  # static only is unaffected
    release.set()
    _wait(runs, started["run_id"])


def test_a_live_start_is_refused_with_the_active_run_id(runs, tmp_path, monkeypatch):
    monkeypatch.setattr(quality_http, "_assess_locked", lambda *args, **kwargs: {"report_id": "r"})
    benchmarks = PerformanceStore(tmp_path / "quality.sqlite")
    benchmarks.run_store = runs
    benchmark_id, _ = benchmarks.claim_run("alice", PROJECT, "t1", 60, {})
    with pytest.raises(quality_http.LiveBusy) as busy:
        quality_http._start_background_assessment(PROJECT, REVISION, "alice", "args", live_plan=_plan())
    assert busy.value.active_run_id == benchmark_id


def test_a_running_replay_of_the_user_blocks_a_live_start(runs, monkeypatch, tmp_path):
    from regression.store import RegressionStore

    monkeypatch.setattr(quality_http, "_assess_locked", lambda *args, **kwargs: {"report_id": "r"})
    regression = RegressionStore(tmp_path / "regression.sqlite")
    regression.run_store = runs
    check = regression.create(PROJECT, REVISION, "rev_" + "b" * 32)
    replay = regression.claim_run(PROJECT, check["check_id"], "baseline", "t1", user_id="alice")
    with pytest.raises(quality_http.LiveBusy) as busy:
        quality_http._start_background_assessment(PROJECT, REVISION, "alice", "args", live_plan=_plan())
    assert busy.value.active_run_id == replay["run_id"]
    quality_http._start_background_assessment(PROJECT, REVISION, "bob", "args", live_plan=_plan())


# ----- the session (plan task 5; clauses 8-10, 13) ----------------------------------------------------

def test_every_request_carries_the_run_header_and_is_rate_limited():
    stub, clock = Stub(), Clock()
    session = live.LiveSession(_plan(), run_id="rid", sender=stub, clock=clock, sleep=clock.sleep)
    for _ in range(3):
        session.request("GET", "/", probe="p", headers={live.RUN_HEADER: "spoofed"})
    assert {item["headers"][live.RUN_HEADER] for item in stub.sent} == {"rid"}
    assert clock.slept == [0.2, 0.2]
    assert [entry["method"] for entry in session.log] == ["GET"] * 3


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "TRACE"])
def test_writes_never_reach_a_target_not_marked_disposable(method):
    stub = Stub()
    session = live.LiveSession(_plan(), run_id="rid", sender=stub)
    with pytest.raises(live.WriteRefused):
        session.request(method, "/orders", probe="write")
    assert stub.sent == [] and session.requests == 0
    live.LiveSession(_plan(disposable=True, level=2), run_id="rid", sender=stub).request(method, "/orders", probe="write")
    assert stub.sent[0]["method"] == method


def test_limits_make_the_live_part_partial():
    def many(session, _context, _result):
        while True:
            session.request("GET", "/x", probe="many")

    result = live.run(_plan(), {}, sender=Stub(), sleep=lambda _s: None, stages=[many])
    assert result["outcome"] == "partial" and "request limit" in result["reason"]
    assert result["provenance"]["requests"] == live.REQUEST_LIMIT[1]
    assert result["stages"] == [{"name": "many", "status": "stopped"}]

    clock = Clock()

    def slow(session, _context, _result):
        clock.now += live.TIME_LIMIT_SECONDS[1]
        session.request("GET", "/x", probe="slow")

    result = live.run(_plan(), {}, sender=Stub(), clock=clock, sleep=clock.sleep, stages=[slow])
    assert result["outcome"] == "partial" and "time limit" in result["reason"]
    assert result["provenance"]["requests"] == 1  # only the reachability request went out


def test_cancellation_stops_the_live_part_at_once():
    stub, calls = Stub(), {"n": 0}

    def cancelled():
        calls["n"] += 1
        return calls["n"] > 2

    def probes(session, _context, _result):
        for _ in range(10):
            session.request("GET", "/x", probe="p")

    with pytest.raises(live.LiveCancelled):
        live.run(_plan(), {}, sender=stub, cancel_requested=cancelled, sleep=lambda _s: None, stages=[probes])
    assert len(stub.sent) == 2


def test_an_unreachable_target_is_unavailable_and_a_failing_stage_keeps_the_others():
    result = live.run(_plan(), {}, sender=Stub(status=None))
    assert result["outcome"] == "unavailable" and "could not be reached" in result["reason"]

    def broken(_session, _context, _result):
        raise KeyError("bug")

    def finding(session, _context, result):
        session.request("HEAD", "/", probe="finding")
        result["findings"].append({"rule": "live.example"})

    def writes(session, _context, _result):
        session.request("POST", "/orders", probe="write")

    result = live.run(_plan(), {}, sender=Stub(), sleep=lambda _s: None, stages=[broken, writes, finding])
    assert result["outcome"] == "partial" and result["findings"] == [{"rule": "live.example"}]
    assert [stage["status"] for stage in result["stages"]] == ["failed", "failed", "completed"]
    assert {entry["method"] for entry in result["provenance"]["request_log"]} <= live.SAFE_METHODS


def test_provenance_records_settings_and_counts_but_no_credentials():
    plan = _plan(auth_mode="http_login", auth={"mode": "http_login", "username": "u", "password": "hunter2"},
                 thresholds={"p95_ms": 500})
    result = live.run(plan, {}, run_id="rid", sender=Stub(), sleep=lambda _s: None)
    saved = result["provenance"]
    assert {key: saved[key] for key in ("run_id", "target_name", "level", "auth_mode", "budgets", "requests", "outcome")} == {
        "run_id": "rid", "target_name": "local", "level": 1, "auth_mode": "http_login", "budgets": {"p95_ms": 500},
        "requests": 1, "outcome": "completed"}
    assert saved["tool_versions"] == {"live_probes": live.LIVE_PROBES_VERSION}
    assert "hunter2" not in json.dumps(result)


# ----- the assessment (plan tasks 5 and 6) -------------------------------------------------------------

def _zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    return buffer.getvalue()


@pytest.fixture
def assess(monkeypatch, tmp_path):
    import code_quality.flow_tracing as flow_tracing
    import code_quality.php_design as php_design
    import code_quality.rules as rules
    import code_quality.semantic_context as semantic_context
    import code_quality.service as service

    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    store = service.ReportStore(tmp_path / "quality.db")
    order = []
    monkeypatch.setattr(rules, "CustomRuleStore", lambda: type("Rules", (), {"enabled": lambda self, _u, _p=None: []})())
    monkeypatch.setattr(service, "_run_static_rules", lambda *_args: ([], [], None))
    monkeypatch.setattr(semantic_context, "retrieve_revision_context", lambda *_args: (
        {"status": "available_no_matches", "revision_id": REVISION, "retriever_version": "test", "query_count": 0,
         "evidence_count": 0, "reason": "No matches."}, []))
    monkeypatch.setattr(flow_tracing, "retrieve_revision_call_traces", lambda *_args, **_kw: (
        {"status": "unavailable", "revision_id": REVISION, "tracer_version": "test", "flow_types": [], "limits": {},
         "edge_types": [], "reason": "Unavailable."}, []))
    monkeypatch.setattr(php_design, "build_php_assessment_evidence_from_archive",
                        lambda *_args: ({"status": "unavailable", "reason": "Isolated."}, [], []))
    reviews = service._run_category_reviews

    def category_reviews(*args, **kwargs):
        order.append("reviews")
        return reviews(*args, **kwargs)

    monkeypatch.setattr(service, "_run_category_reviews", category_reviews)

    def score(evidence, *_args, **_kwargs):
        order.append("score")
        return ({category: {"assessed": True, "score": 60, "reason": "Reviewed.",
                            "evidence_ids": [next(row["evidence_id"] for row in evidence
                                                  if row.get("category") == category and row.get("kind") != "coverage")]}
                 for category in service.SOURCE_CATEGORIES}, "test-model", "test-provider", None, [], [])

    monkeypatch.setattr(service, "_score", score)

    def run(**kwargs):
        return service.assess_revision(PROJECT, REVISION, {"commit_sha": "a" * 40, "source_archive_sha256": "b" * 64},
                                       _zip({"src/Keep.php": "<?php\nreturn true;\n", "README.md": "# Pizza\n"}),
                                       "alice", store, **kwargs)

    return type("Assess", (), {"run": staticmethod(run), "store": store, "order": order, "service": service})


def test_an_assessment_without_a_target_has_no_live_part(assess):
    report = assess.run()
    assert "live" not in report
    assert assess.store.history(PROJECT)[0]["live"] is None


def test_the_live_part_runs_after_static_evidence_and_before_reviews_and_is_saved(assess, monkeypatch):
    stub = Stub()
    monkeypatch.setattr(live, "send", stub)
    seen = {}

    def stage(session, context, result):
        assess.order.append("live")
        seen["findings"] = context["findings"]
        session.request("GET", "/health", probe="health")

    report = assess.run(live_plan=_plan(), live_stages=[stage])
    assert assess.order.index("live") < assess.order.index("reviews") < assess.order.index("score")
    assert isinstance(seen["findings"], list)
    assert report["live"]["outcome"] == "completed" and report["live"]["requests"] == 2
    assert {item["headers"][live.RUN_HEADER] for item in stub.sent} == {_plan()["run_id"]}
    assert assess.store.get_report(PROJECT, report["report_id"])["live"] == report["live"]
    assert assess.store.history(PROJECT)[0]["live"] == {"outcome": "completed", "target_name": "local",
                                                        "origin": "http://host.docker.internal:8080", "level": 1,
                                                        "auth_mode": "public"}


def test_an_unreachable_target_never_hides_the_score(assess, monkeypatch):
    monkeypatch.setattr(live, "send", Stub(status=None))
    report = assess.run(live_plan=_plan(), live_stages=[])
    assert report["live"]["outcome"] == "unavailable"
    assert all(report["categories"][category]["score"] == 60 for category in assess.service.SOURCE_CATEGORIES)


def test_an_unexpected_live_failure_scores_from_static_evidence(assess, monkeypatch):
    def explode(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(live, "run", explode)
    report = assess.run(live_plan=_plan())
    assert report["live"]["outcome"] == "not_run" and "static evidence" in report["live"]["reason"]


def test_a_cancelled_assessment_saves_no_report(assess, monkeypatch):
    monkeypatch.setattr(live, "send", Stub())
    with pytest.raises(assess.service.AssessmentCancelled):
        assess.run(live_plan=_plan(), live_stages=[], cancel_requested=lambda: True)
    assert assess.store.history(PROJECT) == []


def test_a_cancelled_background_run_is_recorded_as_cancelled(runs, monkeypatch):
    def cancelled(*_args, **_kwargs):
        raise quality_http.AssessmentCancelled("The assessment was cancelled during its live checks; no report was saved.")

    monkeypatch.setattr(quality_http, "_assess_locked", cancelled)
    started = quality_http._start_background_assessment(PROJECT, REVISION, "alice", "args", live_plan=_plan())
    run = _wait(runs, started["run_id"])
    assert (run["status"], run["error_code"]) == ("cancelled", "cancelled")


# ===== Phase 2: passive checks and safe probes (plan tasks 7-11) ======================================

import code_quality.live_checks as checks
from code_quality.route_authorization import RULE_ID as ROUTE_RULE


class Site:
    """A stub target: ``routes`` maps a path to (status, headers, body); anything else is a 404."""

    def __init__(self, routes=None, default=(404, [("content-type", "text/html")], b"<h1>Not found</h1>")):
        self.routes, self.default, self.sent = routes or {}, default, []

    def __call__(self, origin, pinned, method, path, headers):
        self.sent.append({"method": method, "path": path, "headers": dict(headers)})
        status, response_headers, body = self.routes.get(path, self.default)
        if callable(body):
            body = body(headers)
        return {"status": status, "headers": list(response_headers), "body": body, "truncated": False, "error": None,
                "elapsed_ms": 2.0}


def _run(site, plan=None, context=None, **kwargs):
    return live.run(plan or _plan(), context or {}, sender=site, sleep=lambda _s: None,
                    stages=checks.stages((plan or _plan())["level"]), finalize=checks.finalize, **kwargs)


def _rules(result):
    return {row["rule"] for row in result["findings"]}


SECURE = [("content-type", "text/html"), ("content-security-policy", "default-src 'self'; frame-ancestors 'none'"),
          ("x-content-type-options", "nosniff"), ("strict-transport-security", "max-age=31536000")]


def test_exposure_probes_come_from_plugin_knowledge_and_name_real_config_risk_rules():
    from pathlib import Path

    from agent.core.records import exposure_probe_records
    from agent.plugins.frameworks.laravel.knowledge import lists as laravel_lists
    from agent.plugins.frameworks.symfony.knowledge import lists as symfony_lists

    for framework, lists in (("laravel", laravel_lists), ("symfony", symfony_lists)):
        records = exposure_probe_records(framework, lists().entries("exposure_probes"))
        assert records and all(record.method in {"GET", "HEAD"} and record.source for record in records)
        risk_source = (Path(checks.__file__).parents[1] / "agent/plugins/frameworks" / framework / "config_risks.py").read_text()
        assert all(f'"{rule}"' in risk_source for record in records for rule in record.risk_rules)


def test_passive_checks_report_one_finding_per_rule_with_routes_and_cookie_names():
    page = (200, [("content-type", "text/html"), ("server", "nginx/1.25.3"),
                  ("set-cookie", "session=abc; path=/"), ("set-cookie", "XSRF-TOKEN=x; path=/; samesite=lax")], b"<html>")
    result = _run(Site({"/": page}), _plan(level=0, origin="https://shop.example.com"))
    findings = {row["rule"]: row for row in result["findings"]}
    assert {"live-missing-hsts", "live-missing-csp", "live-missing-frame-protection", "live-missing-nosniff",
            "live-cookie-without-secure", "live-cookie-without-httponly", "live-cookie-without-samesite",
            "live-version-banner"} <= set(findings)
    assert findings["live-cookie-without-httponly"]["live"]["cookies"] == ["session"]  # a CSRF cookie is exempt
    assert findings["live-version-banner"]["live"]["headers"] == ["server"]
    assert findings["live-missing-csp"]["evidence_id"] == checks.live_finding(
        "live-missing-csp", "security", "warning", "", method="ANY", route="*", level=1)["evidence_id"]
    assert "abc" not in json.dumps(result)


def test_a_well_configured_page_has_no_passive_findings():
    result = _run(Site({"/": (200, SECURE, b"<html>")}), _plan(level=0, origin="https://shop.example.com"))
    assert result["findings"] == []


def test_error_disclosure_keeps_a_short_redacted_excerpt_and_5xx_is_a_reliability_finding():
    trace = (b"<html>SQLSTATE[42S02]: table missing password=hunter22 in query\nStack trace:\n#0 /var/www/app.php(12)"
             + b"x" * 2000)
    site = Site({"/": (200, SECURE, b"ok"), "/.env": (500, [("content-type", "text/html")], trace)})
    result = _run(site, _plan(level=1))
    disclosure = next(row for row in result["findings"] if row["rule"] == "live-error-disclosure")
    assert disclosure["severity"] == "error" and len(disclosure["live"]["excerpt"]) <= checks.MAX_EXCERPT
    assert "hunter22" not in disclosure["live"]["excerpt"] and "[redacted]" in disclosure["live"]["excerpt"]
    server_error = next(row for row in result["findings"] if row["rule"] == "live-server-error")
    assert server_error["category"] == "reliability" and server_error["live"]["route"] == "/.env"


def _route_context(*decisions):
    findings, routes = [], []
    for index, (method, path) in enumerate(decisions, start=1):
        evidence_id = f"ev_route{index}"
        findings.append({"evidence_id": evidence_id, "rule": ROUTE_RULE, "file": "app/Http/Controllers/C.php",
                         "line": 10 * index, "category": "security"})
        routes.append({"method": method, "path": path, "status": "unprotected", "file": "app/Http/Controllers/C.php",
                       "line": 10 * index, "handler": f"C::a{index}"})
    return {"findings": findings, "planning": {"routes": routes, "exposure_probes": []}}


def test_unprotected_routes_are_confirmed_refuted_or_left_untested_with_a_reason():
    context = _route_context(("GET", "/admin/orders"), ("GET", "/account"), ("GET", "/reports/{id}"),
                             ("POST", "/orders"), ("GET", "/login-wall"))
    site = Site({"/": (200, SECURE, b"ok"), "/admin/orders": (200, SECURE, b"<table>orders</table>"),
                 "/account": (302, [("location", "/login")], b""), "/reports/1": (403, SECURE, b""),
                 "/login-wall": (200, SECURE, b'<form><input type="password"></form>')})
    result = _run(site, _plan(), context)
    states = {key: (value["state"], value.get("reason")) for key, value in result["confirmations"].items()}
    assert states == {"ev_route1": ("confirmed", None), "ev_route2": ("not_reproduced", None),
                      "ev_route3": ("not_reproduced", None),
                      "ev_route4": ("not_tested", "write_method_on_non_disposable_target"),
                      "ev_route5": ("not_reproduced", None)}
    assert all(request["method"] in live.SAFE_METHODS for request in site.sent)
    assert all("authorization" not in {key.lower() for key in request["headers"]} for request in site.sent)


def test_level_zero_sends_no_probes_and_marks_testable_findings_not_selected():
    context = _route_context(("GET", "/admin"))
    site = Site({"/": (200, SECURE, b"ok")})
    result = _run(site, _plan(level=0), context)
    assert [request["path"] for request in site.sent] == ["/"]
    assert result["confirmations"]["ev_route1"] == {"state": "not_tested", "reason": "level_not_selected",
                                                    "method": "GET", "route": "/admin"}


def test_limits_leave_untested_findings_marked_budget():
    context = _route_context(*[("GET", f"/r{index}") for index in range(5)])
    original = live.REQUEST_LIMIT[1]
    live.REQUEST_LIMIT[1] = 3
    try:
        result = _run(Site({"/": (200, SECURE, b"ok")}, default=(401, SECURE, b"")), _plan(), context)
    finally:
        live.REQUEST_LIMIT[1] = original
    assert result["outcome"] == "partial"
    assert {value.get("reason") for value in result["confirmations"].values() if value["state"] == "not_tested"} == {"budget"}


def _probe(**overrides):
    return {"framework": "fw", "probe": "debug-tool", "method": "GET", "path": "/_tool", "statuses": [200],
            "rule": "live-debug-tool-exposed", "severity": "error", "message": "Tool exposed.", "category": "security",
            "risk_rules": ["fw-debug-tool"], "body_contains": ["ToolMarker"], "location_contains": None,
            "source": "https://example.com/docs", **overrides}


def test_exposure_probes_confirm_linked_risks_and_report_their_own_finding():
    context = {"findings": [{"evidence_id": "ev_risk", "rule": "fw-debug-tool", "file": "composer.json", "line": 3}],
               "planning": {"routes": [], "exposure_probes": [_probe()]}}
    result = _run(Site({"/": (200, SECURE, b"ok"), "/_tool": (200, SECURE, b"<title>ToolMarker</title>")}), _plan(), context)
    assert result["confirmations"]["ev_risk"]["state"] == "confirmed"
    finding = next(row for row in result["findings"] if row["rule"] == "live-debug-tool-exposed")
    assert finding["live"]["confirms"] == ["ev_risk"] and finding["live"]["source"] == "https://example.com/docs"

    refuted = _run(Site({"/": (200, SECURE, b"ok"), "/_tool": (403, SECURE, b"ToolMarker")}), _plan(), context)
    assert refuted["confirmations"]["ev_risk"]["state"] == "not_reproduced"
    assert "live-debug-tool-exposed" not in _rules(refuted)


def test_leaked_paths_need_their_signature_not_just_a_200():
    spa = (200, [("content-type", "text/html")], b"<html><div id=app></div></html>")
    site = Site({"/": (200, SECURE, b"ok"), "/.env": (200, [("content-type", "text/plain")], b"APP_KEY=base64:abc\nDB_PASSWORD=x\n"),
                 "/.git/HEAD": spa, "/backup.zip": (200, [("content-type", "application/zip")], b"PK\x03\x04rest")}, default=spa)
    result = _run(site, _plan())
    exposed = sorted(row["live"]["route"] for row in result["findings"] if row["rule"] == "live-exposed-file")
    assert exposed == ["/.env", "/backup.zip"]
    assert "DB_PASSWORD" not in json.dumps(result)


def test_cors_reports_an_echoed_origin_with_credentials():
    def echo(headers):
        return b"{}"

    cors_headers = [("content-type", "application/json"), ("access-control-allow-origin", checks.FOREIGN_ORIGIN),
                    ("access-control-allow-credentials", "true"), ("x-content-type-options", "nosniff")]
    context = {"findings": [], "planning": {"routes": [{"method": "GET", "path": "/api/me", "status": "protected"}],
                                            "exposure_probes": []}}
    result = _run(Site({"/": (200, SECURE, b"ok"), "/api/me": (200, cors_headers, echo)}), _plan(), context)
    finding = next(row for row in result["findings"] if row["rule"] == "live-cors-credentials-any-origin")
    assert finding["severity"] == "error" and finding["live"]["examples"] == ["/api/me"]


def test_a_confirmed_finding_weighs_more_and_not_reproduced_keeps_its_weight():
    from code_quality.deterministic_scoring import score_categories

    def score(state):
        row = {"evidence_id": "ev_1", "kind": "finding", "category": "security", "rule": "r", "severity": "error",
               **({"confirmation": {"state": state}} if state else {})}
        coverage = {"security": {"status": "covered", "supported": True}}
        return score_categories([row], coverage, [])["security"]["score"]

    assert score("confirmed") < score(None) == score("not_reproduced") == score("not_tested")


def test_live_findings_and_confirmations_reach_the_report(assess, monkeypatch):
    route_finding = {"file": "app/C.php", "line": 7, "rule": ROUTE_RULE, "category": "security", "severity": "warning",
                     "message": "GET /admin (C::index) has no authorization guard."}
    import code_quality.framework_evidence as framework_evidence

    monkeypatch.setattr(framework_evidence, "run_on_archive", lambda *_args, **_kwargs: (
        [route_finding], {"checks": [], "capabilities": []}))
    monkeypatch.setattr(checks, "planning_records", lambda *_args, **_kwargs: {
        "routes": [{"method": "GET", "path": "/admin", "status": "unprotected", "file": "app/C.php", "line": 7}],
        "exposure_probes": [], "reason": None})
    monkeypatch.setattr(live, "send", Site({"/": (200, [("content-type", "text/html")], b"<html>"),
                                            "/admin": (200, SECURE, b"<table>")}))
    static = assess.run()
    report = assess.run(live_plan=_plan())

    assert report["rubric_version"] == static["rubric_version"] == "code-quality-rubric-10"
    confirmed = [row for row in report["findings"] if row.get("rule") == ROUTE_RULE]
    assert confirmed and confirmed[0]["confirmation"]["state"] == "confirmed"
    assert {"live-missing-csp", "live-missing-nosniff"} <= {row["rule"] for row in report["findings"] if row.get("live")}
    assert all(row["category"] in assess.service.LIVE_CATEGORIES for row in report["findings"] if row.get("live"))
    assert "confirmation" not in json.dumps(static["findings"])
