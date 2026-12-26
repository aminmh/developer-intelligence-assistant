"""Live target evidence, plan Phase 1: targets, start validation, orchestration, limits and provenance.

Contract: @.archcore/code-quality/live-target-evidence.spec.md. Every test talks to a stub sender; nothing
here opens a socket.
"""
import io
import json
import re
import threading
import zipfile

import pytest
from fastapi import HTTPException

import code_quality.http as quality_http
import code_quality.live as live
import code_quality.performance as performance
from infra import live_targets
import runs.store as run_store
from code_quality.performance import PerformanceBusy, PerformanceStore
from infra.target_settings import validate_login, validate_target
from infra.live_targets import PerformanceError

PROJECT = "pizza"
REVISION = "rev_" + "a" * 32


@pytest.fixture(autouse=True)
def developer_mode(monkeypatch):
    monkeypatch.setenv("APP_DEPLOYMENT_MODE", "developer")
    monkeypatch.setattr(live_targets, "_validate_resolved_target", lambda _origin: None)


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
        for key in ("disposable", "reset_path", "browser_hosts", "browser_pages", "ownership", "health_path",
                    "revision_check"):
            config.pop(key, None)
        db.execute("UPDATE performance_targets SET config_json=?", (json.dumps(config),))
    loaded = store.get_target("alice", PROJECT, target["target_id"])
    assert (loaded["disposable"], loaded["reset_path"], loaded["browser_hosts"], loaded["ownership"]) == (False, None, [], None)
    assert (loaded["health_path"], loaded["revision_check"]) == (None, None)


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
    assert live.prepare(bearer, 1)["auth"] == {"mode": "bearer", "missing": True}  # the run pauses and asks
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
    stub = Stub(status=None)
    result = live.run(_plan(), {}, sender=stub, sleep=lambda _s: None)
    assert result["outcome"] == "unavailable" and "could not be reached" in result["reason"]
    assert len(stub.sent) == live.READY_TRIES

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
    import static_rules.rules as rules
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
                                                        "auth_mode": "public", "revision_state": "not_declared"}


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

    def __call__(self, origin, pinned, method, path, headers, body=None):
        self.sent.append({"method": method, "path": path, "headers": dict(headers), "body": body})
        status, response_headers, content = self.routes.get((method, path), self.routes.get(path, self.default))
        if callable(content):
            content = content(headers)
        body = content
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


# ===== Phase 3: live Performance (plan tasks 12-14) ===================================================

import code_quality.live_performance as live_perf


class K6:
    """A stub k6 runner: returns a summary per route, or waits for a stop when ``block`` is set."""

    def __init__(self, routes, *, block=False, returncode=0, on_start=None):
        self.routes, self.block, self.returncode, self.on_start = routes, block, returncode, on_start
        self.stopped, self.scripts = threading.Event(), []

    def __call__(self, script, port, timeout):
        self.scripts.append(script)
        if self.on_start:
            self.on_start()
        if self.block:
            assert self.stopped.wait(5), "k6 was never stopped"
        output = {"runner_version": "k6-test", "routes": self.routes, "login_failures": 0}
        return type("Done", (), {"returncode": self.returncode, "stdout": json.dumps(output).encode()})()


def _route_result(path, *, p95=120.0, error_rate=0.0, count=100, five_xx=0):
    return {"path": path, "count": count, "error_rate": error_rate, "network_errors": 0, "auth_rejected": 0,
            "statuses": {"2xx": count - five_xx, "3xx": 0, "4xx": 0, "5xx": five_xx},
            "latency_ms": {"avg": p95 / 2, "p(95)": p95}}


def _profile(*templates):
    return {"routes": [{"template": template, "path": template.replace("{id}", "1")} for template in templates],
            "workload": {"executor": "constant_vus", "virtual_users": 1, "duration_seconds": 5, "think_time_ms": 0,
                         "warmup_seconds": 0}, "source_run_id": "prev"}


def _perf_run(k6, plan, context=None, **kwargs):
    context = {"project_id": PROJECT, "revision_id": None, "findings": [], "planning": {"routes": [], "exposure_probes": []},
               "k6_runner": k6, "span_reader": lambda *_args: [], **(context or {})}
    site = Site({"/": (200, SECURE, b"ok")}, default=(401, SECURE, b""))
    return live.run(plan, context, sender=site, sleep=lambda _s: None, stages=checks.stages(plan["level"]),
                    finalize=checks.finalize, **kwargs), context


def test_the_benchmark_profile_is_the_targets_latest_benchmark_here_with_its_workload(tmp_path):
    store = PerformanceStore(tmp_path / "quality.sqlite")
    target = store.save_target("alice", PROJECT, _target(virtual_users=3))
    assert performance.benchmark_profile(store, "alice", PROJECT, target) is None
    for run_id, created, routes in (("old", "2026-12-01T00:00:00+00:00", ["/a"]), ("new", "2026-12-02T00:00:00+00:00", ["/orders/1"])):
        store.save_run("alice", PROJECT, {"run_id": run_id, "target_id": target["target_id"], "created_at": created,
                                          "routes": routes, "route_templates": ["/orders/{id}"] if run_id == "new" else routes})
    store.save_run("alice", PROJECT, {"run_id": "other", "target_id": "someone-else", "created_at": "2026-12-03T00:00:00+00:00",
                                      "routes": ["/x"]})
    profile = performance.benchmark_profile(store, "alice", PROJECT, target)
    assert profile["routes"] == [{"template": "/orders/{id}", "path": "/orders/1"}] and profile["source_run_id"] == "new"
    assert profile["workload"]["virtual_users"] == 3


def test_a_live_benchmark_takes_its_own_k6_port_and_counts_against_the_benchmark_limit(runs, tmp_path, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(quality_http, "_assess_locked", lambda *args, **kwargs: release.wait(5) and {"report_id": "r"})
    plan = _plan(benchmark=_profile("/"))
    started = quality_http._start_background_assessment(PROJECT, REVISION, "alice", "args", live_plan=plan)
    assert plan["k6_port"] in performance.LIVE_K6_API_PORTS
    benchmarks = PerformanceStore(tmp_path / "quality.sqlite")
    benchmarks.run_store = runs
    benchmarks.claim_run("bob", PROJECT, "t2", 60, {})          # 2 of MAX_ACTIVE_RUNS with the live benchmark
    with pytest.raises(PerformanceBusy):
        benchmarks.claim_run("carol", PROJECT, "t3", 60, {})
    release.set()
    _wait(runs, started["run_id"])
    level_zero = _plan(level=0, benchmark=_profile("/"), run_id="6f1c7d0e-0000-4000-8000-000000000002")
    quality_http._start_background_assessment(PROJECT, "rev_" + "d" * 32, "dave", "args", live_plan=level_zero)
    assert "k6_port" not in level_zero   # level 0 sends no load


def test_the_benchmark_runs_the_profile_saves_a_record_and_reports_routes_over_budget(tmp_path):
    store = PerformanceStore(tmp_path / "quality.sqlite")
    k6 = K6([_route_result("/fast"), _route_result("/orders/1", p95=900.0, five_xx=3)])
    plan = _plan(benchmark=_profile("/fast", "/orders/{id}"), k6_port=6567, thresholds={})
    result, _ = _perf_run(k6, plan, {"user_id": "alice", "performance_store": store})

    assert plan["run_id"] in k6.scripts[0]                      # k6 requests carry the live run id
    over = [row for row in result["findings"] if row["rule"] == "live-route-over-budget"]
    assert [row["live"]["route"] for row in over] == ["/orders/{id}"] and over[0]["live"]["budget"]["p95_ms"] == 500
    errors = [row for row in result["findings"] if row["rule"] == "live-server-error"]
    assert errors[0]["live"]["route"] == "/orders/{id}" and errors[0]["live"]["server_errors"] == 3
    assert result["benchmark"]["status"] == "partial" and result["benchmark"]["saved"] is True   # 5xx make k6 partial
    assert any("server errors" in reason for reason in result["benchmark"]["partial_reasons"])
    saved = store.history("alice", PROJECT)[0]
    assert saved["run_id"] == plan["run_id"] and saved["made_by"] == "assessment"
    assert "token" not in json.dumps(saved).lower()
    assert result["provenance"]["tool_versions"]["k6"] == performance.K6_VERSION


@pytest.mark.parametrize("plan, reason", [
    (_plan(level=0, benchmark=_profile("/"), k6_port=6567), "level_not_selected"),
    (_plan(benchmark=None), "no_benchmark_profile"),
])
def test_no_benchmark_runs_without_a_profile_or_at_level_zero(plan, reason):
    k6 = K6([])
    result, _ = _perf_run(k6, plan)
    assert result["benchmark"] == {"status": "not_run", "reason": reason} and k6.scripts == []


def test_cancelling_during_the_benchmark_stops_k6_and_saves_nothing(tmp_path, monkeypatch):
    cancel = threading.Event()
    k6 = K6([_route_result("/")], block=True, on_start=cancel.set)   # the user cancels while k6 runs
    calls = []

    def k6_api(port, path, payload=None, method="GET"):
        calls.append((port, path, method, payload))
        k6.stopped.set()
        return {}

    monkeypatch.setattr(performance, "_k6_api", k6_api)
    monkeypatch.setattr(live_perf, "WATCH_INTERVAL", 0.01)
    store = PerformanceStore(tmp_path / "quality.sqlite")
    with pytest.raises(live.LiveCancelled):
        _perf_run(k6, _plan(benchmark=_profile("/"), k6_port=6567),
                  {"user_id": "alice", "performance_store": store}, cancel_requested=cancel.is_set)
    assert calls == [(6567, "/v1/status", "PATCH", live_perf._STOP)]
    assert store.history("alice", PROJECT) == []


def test_reached_files_follow_calls_up_to_three_hops():
    edges = [{"caller": "App\\Http\\OrderController::index", "callee": "App\\A::one", "file": "app/Http/OrderController.php"},
             {"caller": "App\\A::one", "callee": "App\\B::two", "file": "app/A.php"},
             {"caller": "App\\B::two", "callee": "App\\C::three", "file": "app/B.php"},
             {"caller": "App\\C::three", "callee": "App\\D::four", "file": "app/C.php"},
             {"caller": "App\\D::four", "callee": "App\\E::five", "file": "app/D.php"}]
    files = live_perf.reached_files("OrderController::index", "app/Http/OrderController.php", edges)
    assert files == {"app/Http/OrderController.php", "app/A.php", "app/B.php", "app/C.php"}


def test_static_performance_findings_reached_from_a_slow_route_are_confirmed():
    findings = [{"evidence_id": "ev_slow", "category": "performance", "rule": "builtin-select-star", "file": "app/Repo.php", "line": 4},
                {"evidence_id": "ev_fast", "category": "performance", "rule": "builtin-select-star", "file": "app/Menu.php", "line": 9},
                {"evidence_id": "ev_elsewhere", "category": "performance", "rule": "builtin-select-star", "file": "app/X.php", "line": 1}]
    routes = [{"method": "GET", "path": "/orders/{order}", "status": "protected", "handler": "App\\OrderController::show",
               "file": "app/OrderController.php", "line": 10},
              {"method": "GET", "path": "/menu", "status": "public", "handler": "App\\MenuController::index",
               "file": "app/Menu.php", "line": 3}]
    edges = [{"caller": "App\\OrderController::show", "callee": "App\\Repo::find", "file": "app/OrderController.php"},
             {"caller": "App\\Repo::find", "callee": "PDO::query", "file": "app/Repo.php"}]
    k6 = K6([_route_result("/orders/1", p95=2000.0), _route_result("/menu")])
    result, _ = _perf_run(k6, _plan(benchmark=_profile("/orders/{id}", "/menu"), k6_port=6567),
                          {"findings": findings, "planning": {"routes": routes, "exposure_probes": []}, "call_edges": edges})
    states = {key: value["state"] for key, value in result["confirmations"].items()}
    assert states == {"ev_slow": "confirmed", "ev_fast": "not_reproduced"}


def test_tagged_spans_report_query_counts_confirm_n_plus_one_and_count_reached_routes():
    findings = [{"evidence_id": "ev_n1", "category": "performance", "rule": "orm-query-in-loop",
                 "message": "Query inside a loop (N+1).", "file": "app/OrderController.php", "line": 22}]
    routes = [{"method": "GET", "path": "/orders", "status": "protected", "handler": "App\\OrderController::index",
               "file": "app/OrderController.php", "line": 20},
              {"method": "GET", "path": "/menu", "status": "public", "handler": "App\\Menu::index", "file": "app/Menu.php", "line": 1},
              {"method": "GET", "path": "/admin", "status": "protected", "handler": "App\\Admin::index", "file": "app/Admin.php", "line": 1}]
    spans = [{"route": "/orders", "traced": 40, "mean_queries": 31.5, "max_queries": 64},
             {"route": "/menu", "traced": 40, "mean_queries": 2, "max_queries": 2}]
    seen = []
    k6 = K6([_route_result("/orders")])
    result, _ = _perf_run(k6, _plan(benchmark=_profile("/orders"), k6_port=6567),
                          {"findings": findings, "planning": {"routes": routes, "exposure_probes": []}, "call_edges": [],
                           "span_reader": lambda *args: seen.append(args) or spans})
    assert seen[0][2] == _plan()["run_id"]
    many = [row for row in result["findings"] if row["rule"] == "live-many-queries-per-request"]
    assert [row["live"]["route"] for row in many] == ["/orders"] and many[0]["live"]["mean_queries"] == 31.5
    assert result["confirmations"]["ev_n1"]["state"] == "confirmed"
    assert (result["runtime"]["known_routes"], result["runtime"]["reached_routes"]) == (3, 2)


def test_runtime_unavailable_is_recorded_not_fatal():
    result, _ = _perf_run(K6([]), _plan(), {"span_reader": lambda *_args: None})
    assert result["runtime"]["available"] is False and result["outcome"] == "completed"


# ===== Phase 4: level 2 and the scanner container (plan tasks 15-18) ===================================

import asyncio
import importlib.util
from pathlib import Path

import code_quality.live_active as live_active
import code_quality.live_scanner as live_scanner

SCANNER_DIR = Path(__file__).resolve().parents[3] / "scanner"


def _scanner_module(name):
    spec = importlib.util.spec_from_file_location(f"scanner_{name}", SCANNER_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class NoScanner:
    def versions(self):
        raise live_scanner.ScannerUnavailable("The scanner profile is not running.")


def _level2(**overrides):
    return _plan(level=2, disposable=True, reset_path="/_test/reset", **overrides)


def _l2_run(site, plan, context=None):
    context = {"findings": [], "planning": {"routes": [], "exposure_probes": []}, "span_reader": lambda *_a: [],
               "scanner": NoScanner(), **(context or {})}
    return live.run(plan, context, sender=site, sleep=lambda _s: None, stages=checks.stages(plan["level"]),
                    finalize=checks.finalize)


def test_level_two_resets_first_then_confirms_unprotected_writes_without_credentials():
    context = _route_context(("POST", "/orders"), ("DELETE", "/orders/{id}"), ("PUT", "/profile"), ("PATCH", "/cart"))
    site = Site({"/": (200, SECURE, b"ok"), ("POST", "/_test/reset"): (204, [], b""),
                 ("POST", "/orders"): (422, SECURE, b'{"errors":{}}'), ("DELETE", "/orders/1"): (401, SECURE, b""),
                 ("PUT", "/profile"): (419, SECURE, b""), ("PATCH", "/cart"): (204, [], b"")})
    result = _l2_run(site, _level2(), context)
    writes = [request for request in site.sent if request["method"] not in live.SAFE_METHODS]
    assert writes[0]["path"] == "/_test/reset" and result["reset"]["status"] == 204
    states = {key: (value["state"], value.get("reason")) for key, value in result["confirmations"].items()}
    assert states == {"ev_route1": ("confirmed", None), "ev_route2": ("not_reproduced", None),
                      "ev_route3": ("not_tested", "csrf_required"), "ev_route4": ("confirmed", None)}
    assert all("authorization" not in {key.lower() for key in request["headers"]} for request in writes)


def test_a_disposable_target_at_level_one_gets_no_writes_and_says_why():
    context = _route_context(("POST", "/orders"))
    site = Site({"/": (200, SECURE, b"ok")})
    result = _l2_run(site, _plan(disposable=True), context)
    assert all(request["method"] in live.SAFE_METHODS for request in site.sent)
    assert result["confirmations"]["ev_route1"]["reason"] == "level_not_selected"


def test_login_attempt_limits_report_cwe_307_only_when_nothing_refuses_or_slows():
    routes = {"routes": [{"method": "POST", "path": "/login", "status": "public", "file": "a.php", "line": 1}],
              "exposure_probes": []}
    open_site = Site({"/": (200, SECURE, b"ok"), ("POST", "/login"): (302, [("location", "/login")], b"")})
    result = _l2_run(open_site, _level2(), {"planning": routes})
    finding = next(row for row in result["findings"] if row["rule"] == "live-no-login-attempt-limit")
    assert finding["live"]["cwe"] == "CWE-307" and finding["live"]["attempts"] == live_active.LOGIN_ATTEMPTS
    attempts = [request for request in open_site.sent if request["path"] == "/login"]
    assert b"password=" in attempts[0]["body"] and attempts[0]["body"] != attempts[1]["body"]

    calls = []

    def limited(headers):
        calls.append(1)
        return b""

    limited_site = Site({"/": (200, SECURE, b"ok"), ("POST", "/login"): (302, [("location", "/login")], limited)})
    original = limited_site.__call__

    class Limited(Site):
        def __call__(self, *args, **kwargs):
            response = original(*args, **kwargs)
            return {**response, "status": 429} if len(calls) >= 5 else response

    result = _l2_run(Limited(limited_site.routes), _level2(), {"planning": routes})
    assert "live-no-login-attempt-limit" not in _rules(result) and result["attempt_limits"][0]["refused"] is True

    csrf = Site({"/": (200, SECURE, b"ok"), ("POST", "/login"): (419, SECURE, b"")})
    result = _l2_run(csrf, _level2(), {"planning": routes})
    assert result["attempt_limits"][0]["reason"] == "csrf_required" and "live-no-login-attempt-limit" not in _rules(result)


def test_the_zap_plan_stays_on_the_target_and_known_routes_and_tags_every_request():
    routes = [{"method": "GET", "path": "/orders/{order}", "status": "protected", "file": "a.php", "line": 1},
              {"method": "POST", "path": "/orders", "status": "protected", "file": "a.php", "line": 2}]
    plan = live_scanner.zap_plan(_level2(origin="https://shop.example.test", route_params={"/orders/{order}": {"order": "7"}}),
                                 {"planning": {"routes": routes}})
    context = plan["env"]["contexts"][0]
    assert context["urls"] == ["https://shop.example.test/"]
    assert all(pattern.startswith(re.escape("https://shop.example.test")) for pattern in context["includePaths"])
    assert any(re.fullmatch(pattern, "https://shop.example.test/orders/42") for pattern in context["includePaths"])
    assert not any(re.fullmatch(pattern, "https://shop.example.test/other") for pattern in context["includePaths"])
    jobs = {job["type"]: job for job in plan["jobs"]}
    assert jobs["replacer"]["rules"][0]["replacementString"] == _plan()["run_id"]
    assert [request["url"] for request in jobs["requestor"]["requests"]] == [
        "https://shop.example.test/", "https://shop.example.test/orders/7"]
    assert jobs["activeScan"]["parameters"]["context"] == "live"


def test_zap_alerts_are_normalized_by_cwe_and_route_and_confirm_matching_taint():
    routes = [{"method": "GET", "path": "/search", "status": "public", "file": "app/SearchController.php", "line": 1}]
    taint = {"evidence_id": "ev_sql", "category": "security", "rule": "psalm-TaintedSql (CWE-89)",
             "file": "app/Repo.php", "line": 9, "trace": [{"file": "app/SearchController.php", "line": 3},
                                                          {"file": "app/Repo.php", "line": 9}]}
    other = {"evidence_id": "ev_xss", "category": "security", "rule": "psalm-TaintedHtml (CWE-79)", "file": "app/X.php", "line": 1}
    report = {"site": [{"alerts": [
        {"pluginid": "40018", "alert": "SQL Injection", "riskcode": "3", "confidence": "2", "cweid": "89",
         "instances": [{"uri": "https://shop.test/search?q=1", "method": "GET", "param": "q"},
                       {"uri": "https://shop.test/search?q=2", "method": "GET", "param": "q"}]},
        {"pluginid": "10049", "alert": "Storable content", "riskcode": "0", "cweid": "524",
         "instances": [{"uri": "https://shop.test/", "method": "GET"}]}]}]}
    result = {"findings": [], "confirmations": {}}
    count = live_scanner.normalize_zap(report, _level2(), {"findings": [taint, other], "planning": {"routes": routes}}, result)
    assert count == 1
    finding = result["findings"][0]
    assert (finding["rule"], finding["severity"], finding["live"]["route"], finding["live"]["cwe"]) == (
        "zap-40018", "error", "/search", "CWE-89")
    assert result["confirmations"] == {"ev_sql": {"state": "confirmed", "method": "GET", "route": "/search",
                                                  "probe": "zap", "cwe": "CWE-89"}}


def test_schemathesis_gets_the_revisions_schema_or_one_built_from_routes():
    routes = [{"method": "GET", "path": "/orders/{order}", "status": "protected"},
              {"method": "ANY", "path": "/ping", "status": "public"}]
    built, source = live_scanner.openapi_document(_level2(), {"planning": {"routes": routes}})
    assert source == "routes" and set(built["paths"]["/ping"]) == {"get", "post", "put", "patch", "delete"}
    assert built["paths"]["/orders/{order}"]["get"]["parameters"][0]["name"] == "order"
    own = {"openapi": "3.0.3", "paths": {"/a": {}}}
    assert live_scanner.openapi_document(_level2(), {"openapi": own, "planning": {"routes": routes}}) == (own, "revision")
    assert live_scanner.openapi_document(_level2(), {"planning": {"routes": []}}) == (None, "none")


def test_schemathesis_failures_become_reliability_findings():
    output = {"failures": [{"method": "POST", "path": "/orders", "check": "not_a_server_error", "status": 500},
                           {"method": "POST", "path": "/orders", "check": "not_a_server_error", "status": 500},
                           {"method": "GET", "path": "/orders/{order}", "check": "response_schema_conformance", "status": 200},
                           {"method": "GET", "path": "/x", "check": "some_unknown_check"}]}
    result = {"findings": [], "confirmations": {}}
    live_scanner.normalize_schemathesis(output, _level2(), {"planning": {"routes": []}}, result)
    assert [(row["rule"], row["severity"], row["category"]) for row in result["findings"]] == [
        ("schemathesis-server-error", "error", "reliability"),
        ("schemathesis-response-schema-conformance", "warning", "reliability")]


class FakeScanner:
    def __init__(self, outcomes):
        self.outcomes, self.calls = outcomes, []

    def versions(self):
        return {"zap": "2.16.1", "schemathesis": "4.0.3"}

    def run(self, session, tool, job, *, allow, timeout):
        self.calls.append({"tool": tool, "job": job, "allow": allow})
        return self.outcomes[tool]


def test_level_two_runs_both_scanners_through_the_pinned_target_only_and_records_versions():
    scanner = FakeScanner({"zap": {"state": "completed", "report": {"site": []}, "blocked": {"requests": 2, "hosts": 1}},
                           "schemathesis": {"state": "completed", "output": {"failures": []}, "blocked": {}}})
    plan = _level2(origin="https://shop.example.test", pinned="203.0.113.7")
    result = _l2_run(Site({"/": (200, SECURE, b"ok")}), plan,
                     {"scanner": scanner, "planning": {"routes": [{"method": "GET", "path": "/a", "status": "public"}],
                                                       "exposure_probes": []}})
    assert [call["tool"] for call in scanner.calls] == ["zap", "schemathesis"]
    assert all(call["allow"] == [{"host": "shop.example.test", "port": 443, "address": "203.0.113.7"}] for call in scanner.calls)
    assert "token" not in json.dumps(scanner.calls).lower() and "password" not in json.dumps(scanner.calls).lower()
    assert result["provenance"]["tool_versions"]["zap"] == "2.16.1"
    assert result["provenance"]["blocked"] == {"requests": 2, "hosts": 1}


def test_without_the_scanner_profile_level_two_scans_are_unavailable_and_taint_untested():
    taint = {"evidence_id": "ev_sql", "category": "security", "rule": "psalm-TaintedSql (CWE-89)", "file": "a.php", "line": 1}
    result = _l2_run(Site({"/": (200, SECURE, b"ok")}), _level2(), {"findings": [taint]})
    assert result["scanners"]["zap"]["status"] == "unavailable" and result["outcome"] == "completed"
    assert result["confirmations"]["ev_sql"] == {"state": "not_tested", "reason": "scanner_unavailable"}
    assert [stage["status"] for stage in result["stages"] if stage["name"] == "zap"] == ["unavailable"]
    with pytest.raises(live_scanner.ScannerUnavailable):
        live_scanner.ScannerClient(token="").run(None, "zap", {}, allow=[], timeout=1)


def test_the_egress_proxy_allows_only_the_open_jobs_pinned_target():
    proxy = _scanner_module("egress_proxy")
    proxy.JOBS.clear()
    assert proxy.decide("shop.test", 443) == (None, None)
    proxy.allow("job1", [{"host": "Shop.Test", "port": 443, "address": "203.0.113.7"},
                         {"host": "cdn.test", "port": 443}])
    assert proxy.decide("shop.test", 443) == ("203.0.113.7", "job1")
    assert proxy.decide("shop.test", 8443) == (None, None)
    private = lambda *_args, **_kwargs: [(0, 0, 0, "", ("10.0.0.5", 443))]
    public = lambda *_args, **_kwargs: [(0, 0, 0, "", ("93.184.215.14", 443))]
    assert proxy.decide("cdn.test", 443, resolver=private) == (None, None)   # no rebinding to private ranges
    assert proxy.decide("cdn.test", 443, resolver=public) == ("93.184.215.14", "job1")
    assert proxy.decide("evil.test", 443) == (None, None)
    assert proxy.stats("job1")["host_names"] == ["cdn.test", "evil.test", "shop.test"]
    proxy.clear("job1")
    assert proxy.decide("shop.test", 443) == (None, None)
    assert proxy.parse_head(b"CONNECT shop.test:443 HTTP/1.1\r\nHost: shop.test\r\n\r\n")[:3] == ("CONNECT", "shop.test", 443)
    method, host, port, forward = proxy.parse_head(
        b"GET http://shop.test:8080/a?b=1 HTTP/1.1\r\nHost: shop.test\r\nProxy-Authorization: x\r\n\r\n")
    assert (method, host, port) == ("GET", "shop.test", 8080) and forward.startswith(b"GET /a?b=1 HTTP/1.1")
    assert b"Proxy-Authorization" not in forward


def test_the_egress_proxy_forwards_to_the_pinned_address_and_its_control_needs_the_token():
    proxy = _scanner_module("egress_proxy")
    proxy.JOBS.clear()
    proxy.TOKEN = "control-secret"

    async def scenario():
        async def target(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
            await writer.drain()
            writer.close()

        target_server = await asyncio.start_server(target, "127.0.0.1", 0)
        target_port = target_server.sockets[0].getsockname()[1]
        proxy_server = await asyncio.start_server(proxy.handle_proxy, "127.0.0.1", 0)
        control_server = await asyncio.start_server(proxy.handle_control, "127.0.0.1", 0)

        async def ask(port, raw):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(raw)
            await writer.drain()
            data = await reader.read()
            writer.close()
            return data

        proxy_port = proxy_server.sockets[0].getsockname()[1]
        control_port = control_server.sockets[0].getsockname()[1]
        body = json.dumps({"job_id": "j1", "hosts": [{"host": "shop.test", "port": target_port, "address": "127.0.0.1"}]})
        refused = await ask(control_port, f"POST /allow HTTP/1.1\r\nContent-Length: {len(body)}\r\n\r\n{body}".encode())
        allowed = await ask(control_port, (f"POST /allow HTTP/1.1\r\nAuthorization: Bearer control-secret\r\n"
                                           f"Content-Length: {len(body)}\r\n\r\n{body}").encode())
        through = await ask(proxy_port, f"GET http://shop.test:{target_port}/ HTTP/1.1\r\nHost: shop.test\r\n\r\n".encode())
        blocked = await ask(proxy_port, b"GET http://other.test:80/ HTTP/1.1\r\nHost: other.test\r\n\r\n")
        for server in (target_server, proxy_server, control_server):
            server.close()
        return refused, allowed, through, blocked

    refused, allowed, through, blocked = asyncio.run(scenario())
    assert refused.startswith(b"HTTP/1.1 401") and allowed.startswith(b"HTTP/1.1 200")
    assert through.startswith(b"HTTP/1.1 200") and through.endswith(b"ok")
    assert blocked.startswith(b"HTTP/1.1 403")
    assert proxy.stats("j1")["requests"] == 1


def test_the_scanner_service_reads_schemathesis_junit_reports(tmp_path):
    service = _scanner_module("service")
    report = tmp_path / "junit.xml"
    report.write_text("""<testsuites><testsuite>
      <testcase name="POST /orders"><failure message="1. Test Case ID: LRTHQg

- Server error

- Unsupported method incorrect response

    Wrong status for unsupported method TRACE (got 501, expected 405)

[501] Not Implemented:

    `x`

2. Test Case ID: 4NgnBj

- Server error

- Undocumented HTTP status code

    Received: 500

[500] Internal Server Error:

    `- Response violates schema`
"/></testcase>
      <testcase name="GET /orders/{order}"><failure message="1. Test Case ID: a

- Response violates schema

[200] OK:

    `{}`
"/></testcase>
      <testcase name="GET /down"><error type="error">Network Error

SSL verification problem</error></testcase>
    </testsuite></testsuites>""", encoding="utf-8")
    assert service.junit_failures(report) == [
        {"method": "POST", "path": "/orders", "check": "not_a_server_error", "status": 500},
        {"method": "POST", "path": "/orders", "check": "status_code_conformance", "status": 500},
        {"method": "GET", "path": "/orders/{order}", "check": "response_schema_conformance", "status": 200}]
    assert service.unreachable(report) is None   # some cases did get answers
    report.write_text("""<testsuites><testsuite><testcase name="GET /a"><error type="error">Network Error

SSL verification problem</error></testcase></testsuite></testsuites>""", encoding="utf-8")
    assert service.junit_failures(report) == [] and "SSL verification" in service.unreachable(report)
    assert service._env()["REQUESTS_CA_BUNDLE"].endswith("ca-certificates.crt")
    assert service._env()["HTTPS_PROXY"].startswith("http://") and "TOKEN" not in json.dumps(service._env())


def test_the_revisions_openapi_document_is_found_in_the_archive():
    import code_quality.service as service

    archive = _zip({"docs/openapi.yaml": "openapi: 3.0.3\npaths:\n  /a: {}\n", "node_modules/x/openapi.json": "{}"})
    assert service._openapi_from_archive(archive)["paths"] == {"/a": {}}
    assert service._openapi_from_archive(_zip({"README.md": "# x"})) is None


# ===== Phase 5: browser audits (plan tasks 19-22) =====================================================

import code_quality.live_browser as live_browser


def _lighthouse_run(lcp, *, tbt=100.0, cls=0.01, audits=()):
    return {"metrics": {"lcp_ms": lcp, "tbt_ms": tbt, "cls": cls, "fcp_ms": 900.0, "si_ms": 1500.0},
            "scores": {"performance": 0.8, "accessibility": 0.9}, "audits": list(audits)}


def test_pages_come_from_the_target_list_then_front_end_routes_by_screen_views():
    context = {"ui_map_routes": [{"path": "/menu", "file": "src/Menu.vue"}, {"path": "/orders/:id", "file": "src/Order.vue"},
                                 {"path": "/old", "redirect": "/menu"}, {"path": "/admin/*"}],
               "screen_views": [{"route": "/orders/:id", "views": 40}, {"route": "/menu", "views": 3}]}
    pages = live_browser.choose_pages(_plan(browser_pages=["/", "/menu"], route_params={"/orders/{id}": {"id": "12"}}), context)
    assert [(page["path"], page["source"]) for page in pages] == [("/", "listed"), ("/menu", "listed"), ("/orders/12", "ui_map")]
    many = {"ui_map_routes": [{"path": f"/p{index}"} for index in range(20)]}
    assert len(live_browser.choose_pages(_plan(), many)) == live_browser.MAX_PAGES


def test_without_pages_browser_audits_are_not_applicable():
    result = _l2_run(Site({"/": (200, SECURE, b"ok")}), _plan())
    assert result["browser"] == {"status": "not_applicable", "reason": "no_pages"}


def test_the_median_run_decides_metrics_and_audits():
    runs = [_lighthouse_run(4000.0, audits=[{"id": "slow"}]), _lighthouse_run(1000.0, tbt=50.0),
            _lighthouse_run(2600.0, tbt=400.0, audits=[{"id": "median"}])]
    summary = live_browser.page_summary(runs)
    assert summary["metrics"]["lcp_ms"] == 2600.0 and summary["metrics"]["tbt_ms"] == 100.0
    assert summary["audits"] == [{"id": "median"}] and summary["runs"] == 3


def test_lighthouse_results_map_to_categories_and_confirm_static_accessibility_findings():
    static = [{"evidence_id": "ev_alt", "category": "accessibility", "rule": "a11y-img-alt", "file": "src/Menu.vue", "line": 4},
              {"evidence_id": "ev_label", "category": "accessibility", "rule": "a11y-input-no-label", "file": "src/Other.vue", "line": 1}]
    context = {"findings": static, "ui_map_routes": [{"path": "/menu", "file": "src/Menu.vue"}]}
    audits = [{"id": "image-alt", "title": "Images lack alt", "group": "accessibility", "count": 3},
              {"id": "label", "title": "Inputs lack labels", "group": "accessibility", "count": 1},
              {"id": "csp-xss", "title": "No CSP", "group": "security"},
              {"id": "errors-in-console", "title": "Console errors", "group": "reliability", "count": 2},
              {"id": "meta-description", "title": "SEO", "group": "seo"}]
    summary = live_browser.page_summary([_lighthouse_run(3100.0, cls=0.3, audits=audits)])
    result = {"findings": [], "confirmations": {}}
    live_browser.record_page({"route": "/menu", "path": "/menu"}, summary, _plan(), context, result)
    rules = {row["rule"]: row for row in result["findings"]}
    assert set(rules) == {"lighthouse-page-over-budget", "lighthouse-image-alt", "lighthouse-label", "lighthouse-csp-xss",
                          "lighthouse-errors-in-console"}
    assert (rules["lighthouse-image-alt"]["category"], rules["lighthouse-image-alt"]["live"]["elements"]) == ("accessibility", 3)
    assert rules["lighthouse-csp-xss"]["category"] == "security" and rules["lighthouse-errors-in-console"]["category"] == "reliability"
    assert "LCP 3100 ms over 2500 ms" in rules["lighthouse-page-over-budget"]["message"]
    assert result["confirmations"] == {"ev_alt": {"state": "confirmed", "route": "/menu", "probe": "lighthouse", "audit": "image-alt"}}


def test_browser_audits_run_in_the_scanner_with_writes_blocked_and_record_their_settings():
    scanner = FakeScanner({"lighthouse": {"state": "completed", "blocked": {"requests": 0, "hosts": 2}, "pages": [
        {"route": "/menu", "runs": [_lighthouse_run(1200.0)] * 3, "blocked_requests": 1, "blocked_hosts": 2}]}})
    scanner.versions = lambda: {"lighthouse": "12.6.1", "chromium": "131"}
    plan = _plan(origin="https://shop.example.test", pinned="203.0.113.7", browser_pages=["/menu"],
                 browser_hosts=["cdn.example.test"])
    result = _l2_run(Site({"/": (200, SECURE, b"ok")}), plan, {"scanner": scanner})
    call = scanner.calls[0]
    assert call["tool"] == "lighthouse" and call["job"]["block_writes"] is True and call["job"]["runs"] == 3
    assert call["allow"] == [{"host": "shop.example.test", "port": 443, "address": "203.0.113.7"},
                             {"host": "cdn.example.test", "port": 443}, {"host": "cdn.example.test", "port": 80}]
    assert result["provenance"]["lighthouse"] == {"version": "12.6.1", "chromium": "131", "form_factor": "mobile",
                                                  "throttling": "simulate", "runs": 3}
    assert result["provenance"]["audited_pages"][0]["blocked_requests"] == 1
    assert result["provenance"]["tool_versions"]["lighthouse"] == "12.6.1"
    assert result["provenance"]["blocked"]["hosts"] == 2


def _login_plan(**overrides):
    auth = {"mode": "http_login", "login_path": "/login", "username_field": "email", "password_field": "password",
            "csrf_mode": "field", "csrf_path": "/login", "csrf_cookie_name": "XSRF-TOKEN", "csrf_field_name": "_token",
            "csrf_header_name": "", "check_path": "/account", "username": "dev@example.test", "password": "s3cret-pass"}
    return _plan(auth_mode="http_login", auth=auth, browser_pages=["/account"], **overrides)


def test_http_login_targets_are_logged_in_once_and_only_cookies_reach_the_browser():
    scanner = FakeScanner({"lighthouse": {"state": "completed", "pages": [{"route": "/account", "runs": [_lighthouse_run(900.0)]}]}})
    scanner.versions = lambda: {"lighthouse": "12.6.1"}
    login_page = (200, [("content-type", "text/html"), ("set-cookie", "XSRF-TOKEN=tok%3D1; path=/")], b"<form>")
    site = Site({"/": (200, SECURE, b"ok"), ("GET", "/login"): login_page,
                 ("POST", "/login"): (302, [("location", "/account"), ("set-cookie", "session=abc123; HttpOnly")], b""),
                 "/account": (200, SECURE, b"<h1>Account</h1>")})
    result = _l2_run(site, _login_plan(), {"scanner": scanner})
    post = next(request for request in site.sent if request["method"] == "POST")
    assert post["path"] == "/login" and b"_token=tok%3D1" in post["body"] and b"email=dev%40example.test" in post["body"]
    assert {cookie["name"] for cookie in scanner.calls[0]["job"]["cookies"]} == {"XSRF-TOKEN", "session"}
    report = json.dumps({key: value for key, value in result.items() if key != "confirmations"}, default=str)
    assert "abc123" not in report and "s3cret-pass" not in report and result["browser"]["status"] == "completed"


def test_a_failed_login_or_bearer_auth_leaves_pages_behind_login_not_tested():
    scanner = FakeScanner({"lighthouse": {"state": "completed", "pages": []}})
    scanner.versions = lambda: {}
    wall = (302, [("location", "/login")], b"")
    failed = Site({"/": (200, SECURE, b"ok"), ("GET", "/login"): (200, SECURE, b"<form>"), "/account": wall})
    result = _l2_run(failed, _login_plan(), {"scanner": scanner})
    assert result["browser"]["not_tested"] == [{"route": "/account", "reason": "login_failed"}]
    bearer = _plan(auth_mode="bearer", auth={"mode": "bearer", "token": "t0ken-value"}, browser_pages=["/account", "/menu"])
    result = _l2_run(Site({"/": (200, SECURE, b"ok"), "/account": wall, "/menu": (200, SECURE, b"menu")}), bearer, {"scanner": scanner})
    assert result["browser"]["not_tested"] == [{"route": "/account", "reason": "browser_auth_unsupported"}]
    assert [page["url"] for page in scanner.calls[-1]["job"]["pages"]] == [_plan()["origin"] + "/menu"]


def test_only_the_targets_own_login_path_may_be_posted_on_a_non_disposable_target():
    session = live.LiveSession(_login_plan(), run_id="r", sender=Site(), sleep=lambda _s: None)
    session.request("POST", "/login", probe="login", login=True, body=b"")
    with pytest.raises(live.WriteRefused):
        session.request("POST", "/orders", probe="login", login=True, body=b"")
    with pytest.raises(live.WriteRefused):
        session.request("POST", "/login", probe="other", body=b"")


def test_without_the_scanner_browser_audits_are_unavailable_and_the_run_completes():
    result = _l2_run(Site({"/": (200, SECURE, b"ok")}), _plan(browser_pages=["/"]))
    assert result["browser"]["status"] == "unavailable" and result["outcome"] == "completed"


# ===== Phase 7: against a real local HTTP server (plan task 25) =========================================

def test_a_level_one_run_over_real_http_sends_only_safe_tagged_requests_and_finds_what_the_server_shows():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen: list[tuple[str, str, str | None]] = []

    class Handler(BaseHTTPRequestHandler):
        def _answer(self):
            seen.append((self.command, self.path, self.headers.get("X-DevAssistant-Benchmark")))
            path = self.path.split("?", 1)[0]
            if path == "/.env":
                status, kind, body = 200, "text/plain", b"APP_KEY=base64:abc\nDB_PASSWORD=secret\n"
            elif path == "/":
                status, kind, body = 200, "text/html", b"<html><body>shop</body></html>"
            else:
                status, kind, body = 404, "text/html", b"not found"
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Server", "nginx/1.25.3")
            self.send_header("Set-Cookie", "session=abc123; path=/")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        do_GET = do_HEAD = do_OPTIONS = do_POST = do_PUT = do_PATCH = do_DELETE = _answer

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        plan = _plan(origin=f"http://127.0.0.1:{server.server_address[1]}")
        context = {"findings": [], "planning": {"routes": [], "exposure_probes": []}, "span_reader": lambda *_a: [],
                   "scanner": NoScanner()}
        result = live.run(plan, context, sleep=lambda _s: None, stages=checks.stages(1), finalize=checks.finalize)
    finally:
        server.shutdown()
        server.server_close()
    assert seen and result["outcome"] == "completed"
    assert {method for method, _path, _tag in seen} <= {"GET", "HEAD", "OPTIONS"}
    assert {tag for _method, _path, tag in seen} == {plan["run_id"]}
    rules = _rules(result)
    assert {"live-missing-csp", "live-cookie-without-httponly", "live-version-banner", "live-exposed-file"} <= rules
    assert [row["live"]["route"] for row in result["findings"] if row["rule"] == "live-exposed-file"] == ["/.env"]
    assert result["provenance"]["requests"] == len(seen)
    report = json.dumps(result, default=str)
    assert "abc123" not in report and "DB_PASSWORD=secret" not in report


# ----- readiness and revision (spec clauses 6a-6f, failure clauses 3 and 3a) ---------------------------

COMMIT = "0123456789abcdef0123456789abcdef01234567"


def test_targets_keep_a_health_path_and_a_revision_check_and_validate_them():
    config = validate_target(_target(health_path="/healthz", revision_check={"kind": "path", "path": "/version",
                                                                             "field": "commit"}))
    assert config["health_path"] == "/healthz"
    assert config["revision_check"] == {"kind": "path", "path": "/version", "field": "commit"}
    assert validate_target(_target(revision_check={"kind": "header", "header": "X-Revision"}))["revision_check"] == {
        "kind": "header", "header": "X-Revision"}
    assert validate_target(_target(revision_check={"kind": "none"}))["revision_check"] is None
    assert validate_target(_target(health_path=""))["health_path"] is None
    for bad in ({"kind": "header", "header": "X Revision"}, {"kind": "path", "path": "//evil", "field": "commit"},
                {"kind": "path", "path": "/version", "field": "a b"}, {"kind": "cookie"}, "commit"):
        with pytest.raises(PerformanceError):
            validate_target(_target(revision_check=bad))
    with pytest.raises(PerformanceError):
        validate_target(_target(health_path="http://elsewhere/health"))


def test_the_live_plan_carries_the_health_path_and_revision_check(tmp_path):
    store, target = _saved(tmp_path, ownership_statement=True, health_path="/healthz",
                           revision_check={"kind": "header", "header": "X-Revision"})
    plan = live.prepare(store.get_target("alice", PROJECT, target["target_id"]), 1)
    assert (plan["health_path"], plan["revision_check"]) == ("/healthz", {"kind": "header", "header": "X-Revision"})


def test_commits_match_on_a_prefix_of_at_least_seven_hex_characters_ignoring_case():
    assert live.commits_match(COMMIT.upper(), COMMIT[:7])
    assert live.commits_match(COMMIT[:12], COMMIT)
    assert not live.commits_match(COMMIT[:6], COMMIT)
    assert not live.commits_match("1" + COMMIT[1:], COMMIT)
    assert not live.commits_match("not-a-commit", COMMIT)
    assert not live.commits_match(COMMIT, None)


def test_a_gateway_error_at_the_root_is_not_ready_after_three_tries_and_findings_say_why():
    site = Site(default=(502, [("content-type", "text/html")], b"Bad Gateway"))
    clock = Clock()
    result = live.run(_plan(), _route_context(("GET", "/admin")), sender=site, clock=clock, sleep=clock.sleep,
                      stages=checks.stages(1), finalize=checks.finalize)
    assert result["outcome"] == "unavailable" and "not ready: 502" in result["reason"]
    assert [request["path"] for request in site.sent] == ["/"] * live.READY_TRIES
    assert clock.slept.count(live.READY_WAIT_SECONDS) == live.READY_TRIES - 1
    assert result["confirmations"]["ev_route1"]["reason"] == "target_unhealthy"
    assert result["revision"]["state"] is None


def test_an_app_error_at_the_root_is_ready_but_a_named_health_path_needs_2xx():
    site = Site({"/": (500, SECURE, b"boom"), "/healthz": (500, SECURE, b"down")})
    assert _run(site, _plan(level=0))["outcome"] == "completed"
    result = _run(Site({"/healthz": (500, SECURE, b"down")}), _plan(level=0, health_path="/healthz"))
    assert result["outcome"] == "unavailable" and result["provenance"]["health_path"] == "/healthz"
    healthy = Site({"/healthz": (204, SECURE, b""), "/": (200, SECURE, b"ok")})
    assert _run(healthy, _plan(level=0, health_path="/healthz"))["outcome"] == "completed"
    assert healthy.sent[0]["path"] == "/healthz"


def test_a_target_still_starting_is_ready_on_a_later_try():
    answers = iter([(None, "ConnectionRefusedError: refused"), (503, None), (200, None)])

    def starting(origin, pinned, method, path, headers, body=None):
        status, error = next(answers, (200, None))
        return {"status": status, "headers": [], "body": b"ok", "truncated": False, "error": error, "elapsed_ms": 1.0}

    result = live.run(_plan(level=0), {}, sender=starting, sleep=lambda _s: None)
    assert result["outcome"] == "completed" and result["provenance"]["requests"] == 3


def test_a_running_commit_from_a_header_that_matches_is_verified_and_the_checks_run():
    site = Site({"/": (200, [*SECURE, ("x-revision", COMMIT[:12].upper())], b"ok")})
    plan = _plan(level=0, revision_check={"kind": "header", "header": "X-Revision"})
    result = _run(site, plan, {"commit_sha": COMMIT})
    assert result["outcome"] == "completed"
    assert result["provenance"]["revision"] == {"state": "verified", "running": COMMIT[:12], "assessed": COMMIT}


def test_a_different_running_commit_stops_the_live_part_before_any_probe():
    other = "f" * 40
    site = Site({"/": (200, SECURE, b"ok"), "/version": (200, [("content-type", "application/json")],
                                                         json.dumps({"commit": other}).encode())})
    plan = _plan(revision_check={"kind": "path", "path": "/version", "field": "commit"})
    result = _run(site, plan, {**_route_context(("GET", "/admin")), "commit_sha": COMMIT})
    assert [request["path"] for request in site.sent] == ["/", "/version"]
    assert result["outcome"] == "unavailable" and "ffffffffffff" in result["reason"]
    assert result["provenance"]["revision"] == {"state": "mismatch", "running": other, "assessed": COMMIT}
    assert result["confirmations"]["ev_route1"]["reason"] == "revision_mismatch"
    assert all(request["headers"][live.RUN_HEADER] == plan["run_id"] for request in site.sent)


@pytest.mark.parametrize("body", [b"not json", b'{"commit": "dev"}', b'{"other": "abc1234"}', b'["abc1234"]'])
def test_a_target_that_reports_no_usable_commit_is_unverified_and_still_checked(body):
    site = Site({"/": (200, SECURE, b"ok"), "/version": (200, SECURE, body)})
    result = _run(site, _plan(level=0, revision_check={"kind": "path", "path": "/version", "field": "commit"}),
                  {"commit_sha": COMMIT})
    assert result["outcome"] == "completed"
    assert result["provenance"]["revision"] == {"state": "not_reported", "running": None, "assessed": COMMIT}


def test_a_target_without_a_revision_check_is_recorded_as_not_declared():
    result = _run(Site({"/": (200, SECURE, b"ok")}), _plan(level=0), {"commit_sha": COMMIT})
    assert result["provenance"]["revision"]["state"] == "not_declared"


def test_two_routes_to_one_handler_keep_separate_findings():
    from code_quality.live_checks import ROUTE_RULE, _route_findings
    from code_quality.service import _framework_findings

    rows = [{"file": "A.php", "line": 9, "rule": ROUTE_RULE, "category": "security", "message": f"POST {path} (A::b) has no guard"}
            for path in ("/2fa_check", "/api/auth/2fa/verify")]
    findings = _framework_findings(rows)
    assert len({row["evidence_id"] for row in findings}) == 2
    decisions = [{"status": "unprotected", "method": "POST", "path": path, "file": "A.php", "line": 9}
                 for path in ("/2fa_check", "/api/auth/2fa/verify")]
    pairs = _route_findings({"findings": findings, "planning": {"routes": decisions}})
    assert [evidence_id for _, evidence_id in pairs] == [row["evidence_id"] for row in findings]


def test_a_redirect_that_only_adds_the_trailing_slash_is_probed_at_the_route():
    moved = (301, [("location", "http://shop.test/share/country/")], b"")
    elsewhere = (301, [("location", "https://shop.test/login")], b"")
    site = Site({"/": (200, SECURE, b"ok"), "/share/country": moved, "/share/country/": (200, SECURE, b"{}"),
                 "/account": elsewhere})
    result = _run(site, context=_route_context(("GET", "/share/country"), ("GET", "/account")))
    states = {row["route"]: row["state"] for row in result["confirmations"].values()}
    assert states["/share/country"] == "confirmed" and states["/account"] != "confirmed"
    assert "/login" not in [request["path"] for request in site.sent]


def test_a_limit_answered_as_a_server_error_is_not_reported_as_a_broken_login():
    routes = {"routes": [{"method": "POST", "path": "/login", "status": "public", "file": "a.php", "line": 1}],
              "exposure_probes": []}
    site = Site({"/": (200, SECURE, b"ok"), ("POST", "/login"): (401, [], b"")})
    calls = []

    class Limited(Site):
        def __call__(self, *args, **kwargs):
            response = site(*args, **kwargs)
            if response["status"] != 401:
                return response
            calls.append(1)
            return ({**response, "status": 500, "body": b'{"message":"Too many login attempts."}'}
                    if len(calls) == 6 else response)

    result = _l2_run(Limited(site.routes), _level2(), {"planning": routes})
    assert result["attempt_limits"] == [{"route": "/login", "attempts": 6, "refused": True, "slowed": False,
                                         "reason": "refused_with_server_error"}]
    assert "live-no-login-attempt-limit" not in _rules(result)


def test_symfony_inline_route_rules_never_reach_a_scanner():
    routes = [{"method": "GET", "path": "/invoices/{id<\\d{2}>}", "status": "protected"},
              {"method": "GET", "path": "/blog/{page<\\d+>?1}", "status": "public"},
              {"method": "GET", "path": "/list/{sort?name}", "status": "public"}]
    context = {"planning": {"routes": routes}}
    assert [row["path"] for row in live_scanner._known_routes(context)] == ["/invoices/{id}", "/blog/{page?}", "/list/{sort?}"]
    requestor = live_scanner.zap_plan(_level2(origin="https://shop.example.test"), context)["jobs"][1]
    assert not any(set("<>{}\\") & set(request["url"]) for request in requestor["requests"])


def test_the_benchmark_keeps_the_session_cookie_across_k6_iterations():
    from code_quality import performance

    login = validate_login({"login_path": "/login", "username_field": "email", "password_field": "password",
                                         "csrf_mode": "none"})
    workload = performance.validate_workload({})
    cookie = performance.build_script("https://shop.test", ["/me"], workload, {"mode": "http_login", **login, "username": "u", "password": "p"})
    assert '"noCookiesReset":true' in cookie
    assert "noCookiesReset" not in performance.build_script("https://shop.test", ["/me"], workload, {"mode": "bearer", "token": "t"})
