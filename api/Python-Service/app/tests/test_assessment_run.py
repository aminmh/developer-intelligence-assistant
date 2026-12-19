"""An assessment started as a background run survives the page that started it."""
import threading

import pytest
from fastapi import HTTPException

import code_quality.http as quality_http
import runs.store as run_store
from runs.model import ASSESSMENT


@pytest.fixture
def store(tmp_path, monkeypatch):
    store = run_store.RunStore(tmp_path / "runs.sqlite")
    monkeypatch.setattr(run_store, "default_store", lambda: store)
    return store


def _wait_until_finished(store, run_id):
    for _ in range(200):
        run = store.get(run_id)
        if run["status"] not in ("queued", "running"):
            return run
        threading.Event().wait(0.02)
    raise AssertionError("the run did not finish")


def test_a_background_assessment_records_its_report_on_the_run(store, monkeypatch):
    monkeypatch.setattr(quality_http, "_assess_locked", lambda *args, **kwargs: {"report_id": "rep_1"})

    started = quality_http._start_background_assessment("shop", "rev_" + "a" * 32, "user-1", "args")

    run = _wait_until_finished(store, started["run_id"])
    assert (run["analysis_type"], run["status"], run["result_ref"]) == (ASSESSMENT, "succeeded", "rep_1")


def test_a_failed_background_assessment_keeps_the_user_facing_reason(store, monkeypatch):
    def fail(*_args, **_kwargs):
        raise quality_http.AssessmentError("The selected revision is no longer available for assessment.")

    monkeypatch.setattr(quality_http, "_assess_locked", fail)

    started = quality_http._start_background_assessment("shop", "rev_" + "a" * 32, "user-1", "args")

    run = _wait_until_finished(store, started["run_id"])
    assert run["status"] == "failed" and "no longer available" in run["error"] and run["error_code"] == "http_422"


def test_a_second_assessment_of_the_same_revision_is_refused_while_one_runs(store, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(quality_http, "_assess_locked", lambda *args, **kwargs: release.wait(5) and {"report_id": "r"})
    revision = "rev_" + "b" * 32

    first = quality_http._start_background_assessment("shop", revision, "user-1", "args")
    with pytest.raises(HTTPException) as busy:
        quality_http._start_background_assessment("shop", revision, "user-1", "args")
    other = quality_http._start_background_assessment("shop", "rev_" + "c" * 32, "user-1", "args")  # another revision is fine
    release.set()

    assert busy.value.status_code == 409
    _wait_until_finished(store, first["run_id"])
    _wait_until_finished(store, other["run_id"])
