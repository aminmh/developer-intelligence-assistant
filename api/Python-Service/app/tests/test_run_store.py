"""Shared analysis run store.

Contract: .archcore/runs/analysis-run-store.spec.md
"""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

import main  # noqa: F401 — registers the recovery handlers before a fixture replaces them
from runs import store as runs_store
from runs.store import RunBusy, RunStore


@pytest.fixture
def store(tmp_path):
    return RunStore(tmp_path / "runs.sqlite")


@pytest.fixture
def handlers(monkeypatch):
    """Startup handlers for these tests only; the real ones are restored afterwards."""
    registered: dict = {}
    monkeypatch.setattr(runs_store, "_HANDLERS", registered)
    return registered


# --- the store (T1) -------------------------------------------------------------------------------


def test_store_claim_enforces_every_limit_and_names_an_active_run(store):
    first = store.claim("r1", "performance", "pizza", limits=[("user:a", 1), ("all", 2)])
    assert first["status"] == "running" and first["concurrency_keys"] == ["user:a", "all"]
    with pytest.raises(RunBusy) as busy:
        store.claim("r2", "performance", "pizza", limits=[("user:a", 1), ("all", 2)])
    assert (busy.value.active_run_id, busy.value.key) == ("r1", "user:a")
    store.claim("r3", "performance", "pizza", limits=[("user:b", 1), ("all", 2)])
    with pytest.raises(RunBusy) as busy:
        store.claim("r4", "performance", "pizza", limits=[("user:c", 1), ("all", 2)])
    assert busy.value.key == "all"
    assert store.find("r2") is None and store.find("r4") is None
    store.finish("r1", "succeeded")
    store.claim("r4", "performance", "pizza", limits=[("user:c", 1), ("all", 2)])


def test_store_keys_match_whole_keys_only(store):
    store.claim("r1", "regression_check", "pizza", limits=[("regression:check:pizza", 1)])
    store.claim("r2", "regression_check", "pizza-2", limits=[("regression:check:pizza-2", 1)])
    store.claim("r3", "regression_check", "izz", limits=[("regression:check:izz", 1)])
    with pytest.raises(ValueError):
        store.claim("r4", "x", "p", limits=[("a,b", 1)])


def test_store_claims_race_safely(tmp_path):
    path = tmp_path / "runs.sqlite"
    RunStore(path)
    started, busy = [], []
    barrier = threading.Barrier(8)

    def claim(index):
        barrier.wait()
        try:
            started.append(RunStore(path).claim(f"r{index}", "regression_check", "pizza",
                                                 limits=[("regression:check:pizza", 1)]))
        except RunBusy:
            busy.append(index)

    threads = [threading.Thread(target=claim, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(started) == 1 and len(busy) == 7


def test_store_slots_come_from_the_pool_per_type(store):
    assert store.claim("a", "performance", "p", slots=(6565, 6566))["slot"] == 6565
    assert store.claim("b", "performance", "p", slots=(6565, 6566))["slot"] == 6566
    assert store.claim("other", "replay", "p", slots=(6565,))["slot"] == 6565
    with pytest.raises(RunBusy, match="slot"):
        store.claim("c", "performance", "p", slots=(6565, 6566))
    store.finish("a", "failed", error="boom")
    assert store.claim("c", "performance", "p", slots=(6565, 6566))["slot"] == 6565


def test_store_progress_finish_and_cancel_rules(store):
    store.claim("r1", "performance", "p")
    assert store.progress("r1", stage="k6", percent=140, detail="warming up")
    assert (store.get("r1")["stage"], store.get("r1")["percent"]) == ("k6", 100)
    assert store.request_cancel("r1") and store.is_cancel_requested("r1")
    assert RunStore(store.path).is_cancel_requested("r1")  # another process sees it
    assert store.finish("r1", "cancelled")
    assert not store.finish("r1", "failed", error="late")  # clause 8
    assert store.get("r1")["status"] == "cancelled" and store.get("r1")["finished_at"]
    assert not store.progress("r1", percent=5)
    assert not store.request_cancel("r1")
    with pytest.raises(ValueError):
        store.finish("r1", "running")
    with pytest.raises(ValueError):
        store.claim("r1", "performance", "p")


def test_store_lists_by_project_type_and_status_newest_first(store):
    store.claim("a", "performance", "pizza")
    store.claim("b", "regression_check", "pizza")
    store.claim("c", "performance", "burger")
    store.finish("a", "succeeded")
    assert [run["id"] for run in store.list(project_id="pizza")] == ["b", "a"]
    assert [run["id"] for run in store.list(project_id="pizza", analysis_type="performance")] == ["a"]
    assert [run["id"] for run in store.list(status="running")] == ["c", "b"]
    with pytest.raises(ValueError):
        store.list(status="done")


def test_store_recovery_fails_active_runs_and_calls_each_handler_once(store, handlers):
    calls = []
    handlers["performance"] = lambda runs: calls.append(("performance", [r["id"] for r in runs]))
    handlers["regression_check"] = lambda runs: calls.append(("regression_check", [r["id"] for r in runs]))

    def broken(_runs):
        raise RuntimeError("handler down")

    handlers["data_deletion"] = broken
    store.claim("p1", "performance", "pizza")
    store.claim("p2", "performance", "burger")
    store.claim("done", "performance", "pizza")
    store.finish("done", "succeeded")
    assert sorted(store.recover_interrupted()) == ["p1", "p2"]
    assert sorted(calls) == [("performance", ["p1", "p2"]), ("regression_check", [])]
    for run_id in ("p1", "p2"):
        run = store.get(run_id)
        assert (run["status"], run["error_code"]) == ("failed", "interrupted")
    assert store.get("done")["status"] == "succeeded"
    assert store.recover_interrupted() == []


# --- startup and HTTP (T2) ------------------------------------------------------------------------


def test_startup_recovery_runs_from_the_api_lifespan(monkeypatch, tmp_path, handlers):
    from fastapi.testclient import TestClient

    import main

    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    RunStore(tmp_path / "runs.sqlite").claim("left-running", "performance", "pizza")
    with TestClient(main.app):
        pass
    assert RunStore(tmp_path / "runs.sqlite").get("left-running")["error_code"] == "interrupted"


def test_http_lists_runs_and_hides_owner_and_keys(monkeypatch, tmp_path):
    from fastapi import HTTPException

    from runs import http

    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    store = RunStore(tmp_path / "runs.sqlite")
    store.claim("a", "performance", "pizza", limits=[("performance:user:alice", 1)], owner_sub="alice")
    store.claim("b", "regression_check", "pizza")
    store.claim("c", "performance", "burger")
    body = http.list_runs(project_id="pizza", type=None, status=None, limit=50)
    assert [run["id"] for run in body["runs"]] == ["b", "a"]
    assert all("owner_sub" not in run and "concurrency_keys" not in run for run in body["runs"])
    assert [r["id"] for r in http.list_runs(project_id="pizza", type="performance", status="running", limit=50)["runs"]] == ["a"]
    with pytest.raises(HTTPException) as error:
        http.list_runs(project_id="pizza", type=None, status="done", limit=50)
    assert error.value.status_code == 400
    assert any(route.path == "/runs" for route in __import__("main").app.routes)


# --- regression (T3) ------------------------------------------------------------------------------


def _ready_pair(monkeypatch):
    from regression import service

    monkeypatch.setattr(service, "resolve_pair", lambda *_a, **_k: ({}, {}))


def test_regression_concurrent_checks_for_one_project_start_once(monkeypatch, tmp_path):
    from regression.service import RegressionBusy, start_static
    from regression.store import RegressionStore

    _ready_pair(monkeypatch)
    path = tmp_path / "regression.sqlite"
    RegressionStore(path)
    started, busy = [], []
    barrier = threading.Barrier(6)

    def start():
        barrier.wait()
        try:
            started.append(start_static("pizza", "rev_a", "rev_b", store=RegressionStore(path),
                                        runner=lambda *_a, **_k: None, background=False))
        except RegressionBusy as exc:
            busy.append(exc.check_id)

    threads = [threading.Thread(target=start) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(started) == 1 and len(busy) == 5
    assert set(busy) == {started[0]["check_id"]}
    run = RegressionStore(path).run_store.get(started[0]["check_id"])
    assert (run["analysis_type"], run["project_id"], run["base_revision_id"]) == ("regression_check", "pizza", "rev_a")


def test_regression_check_outcome_finishes_its_run(monkeypatch, tmp_path):
    from regression.service import RegressionBusy, start_static
    from regression.store import RegressionStore

    _ready_pair(monkeypatch)
    store = RegressionStore(tmp_path / "regression.sqlite")
    check = start_static("pizza", "rev_a", "rev_b", store=store, runner=lambda *_a, **_k: None, background=False)
    with pytest.raises(RegressionBusy):
        start_static("pizza", "rev_a", "rev_b", store=store, runner=lambda *_a, **_k: None, background=False)
    store.save("pizza", check["check_id"], state="failed", error="impact unavailable")
    assert store.run_store.get(check["check_id"])["status"] == "failed"
    second = start_static("pizza", "rev_a", "rev_b", store=store, runner=lambda *_a, **_k: None, background=False)
    store.save("pizza", second["check_id"], state="done", report=second["report"])
    assert store.run_store.get(second["check_id"])["status"] == "succeeded"


def test_regression_replays_claim_one_per_project_and_finish(tmp_path):
    from regression.store import RegressionStore

    store = RegressionStore(tmp_path / "regression.sqlite")
    check = store.create("pizza", "rev_a", "rev_b")
    run = store.claim_run("pizza", check["check_id"], "baseline", "t1")
    with pytest.raises(RuntimeError) as busy:
        store.claim_run("pizza", check["check_id"], "candidate", "t2")
    assert str(busy.value) == run["run_id"]
    store.finish_run("pizza", run["run_id"], "completed", {"ok": True})
    assert store.run_store.get(run["run_id"])["status"] == "succeeded"
    store.claim_run("pizza", check["check_id"], "candidate", "t2")


def test_regression_startup_handlers_fail_checks_and_replays(monkeypatch, tmp_path):
    from regression import store as regression_store
    from regression.store import RegressionStore

    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    store = RegressionStore(tmp_path / "regression.sqlite")
    check = store.create("pizza", "rev_a", "rev_b")
    store.save("pizza", check["check_id"], state="running")
    run = store.claim_run("pizza", check["check_id"], "baseline", "t1")
    assert sorted(RunStore(tmp_path / "runs.sqlite").recover_interrupted()) == [run["run_id"]]
    assert store.get("pizza", check["check_id"])["state"] == "failed"
    assert store.get_run("pizza", run["run_id"])["state"] == "failed"
    assert regression_store.on_checks_interrupted([]) == 0


# --- benchmarks (T4) ------------------------------------------------------------------------------


def test_benchmark_claim_keeps_limits_and_takes_a_port_slot(tmp_path):
    from code_quality import performance
    from code_quality.performance import PerformanceBusy, PerformanceStore

    store = PerformanceStore(tmp_path / "code_quality.sqlite")
    first, port = store.claim_run("alice", "pizza", "t1", 60, {"revision_id": "rev_x"})
    run = store.run_store.get(first)
    assert (run["analysis_type"], run["slot"], run["revision_id"]) == ("performance", port, "rev_x")
    with pytest.raises(PerformanceBusy) as busy:
        store.claim_run("alice", "pizza", "t1", 60, {})
    assert busy.value.active_run_id == first
    _, second = store.claim_run("bob", "pizza", "t2", 60, {})
    assert {port, second} == set(performance.K6_API_PORTS)
    with pytest.raises(PerformanceBusy, match="maximum"):
        store.claim_run("carol", "pizza", "t3", 60, {})


def test_benchmark_cancel_is_recorded_on_the_run_and_survives_the_process(tmp_path, monkeypatch):
    from code_quality import performance
    from code_quality.performance import PerformanceStore, cancel_job

    store = PerformanceStore(tmp_path / "code_quality.sqlite")
    run_id, port = store.claim_run("alice", "pizza", "t1", 60, {})
    monkeypatch.setattr(performance, "_k6_api", lambda *_a, **_k: (_ for _ in ()).throw(OSError("k6 gone")))
    assert cancel_job({"state": "running", "port": port, "run_id": run_id}, store.run_store)
    assert PerformanceStore(tmp_path / "code_quality.sqlite").run_store.is_cancel_requested(run_id)
    store.finish_job(run_id, "completed")
    assert store.run_store.get(run_id)["status"] == "cancelled"
    assert not hasattr(performance, "_CANCELLED")


def test_benchmark_outcomes_finish_the_run(tmp_path):
    from code_quality.performance import PerformanceStore

    store = PerformanceStore(tmp_path / "code_quality.sqlite")
    ok, _ = store.claim_run("alice", "pizza", "t1", 60, {})
    store.finish_job(ok, "completed")
    bad, _ = store.claim_run("alice", "pizza", "t1", 60, {})
    store.finish_job(bad, "failed", "unreachable")
    assert [store.run_store.get(r)["status"] for r in (ok, bad)] == ["succeeded", "failed"]


def test_benchmark_restart_fails_run_and_job_without_opening_performance(tmp_path, monkeypatch):
    from code_quality.performance import PerformanceStore

    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    store = PerformanceStore(tmp_path / "code_quality.sqlite")
    run_id, _ = store.claim_run("alice", "pizza", "t1", 60, {})
    RunStore(tmp_path / "runs.sqlite").recover_interrupted()
    assert store.run_store.get(run_id)["error_code"] == "interrupted"
    assert store.job("alice", "pizza", run_id)["state"] == "failed"
