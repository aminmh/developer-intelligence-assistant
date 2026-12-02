import json
import os
import subprocess
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from infra import bug_reporting as reports
from routers import bug_reporting as routes


BUILD = "a" * 40
EVENT = {"component": "ui", "operation": "render", "kind": "TypeError", "frames": [
    {"path": "assets/app-abc123.js", "line": 1, "column": 201}], "steps": ["ui.render"]}


def test_internal_routes_enforce_consent_and_privacy(tmp_path, monkeypatch):
    queue = reports.Reporter(tmp_path / "queue.db", BUILD, "")
    monkeypatch.setattr(routes, "reporter", lambda: queue)
    monkeypatch.setenv("RAG_CALLBACK_SECRET", "secret-for-test")
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    assert client.put("/bug-reporting", json={"active": True}).status_code == 401
    client.headers.update({"X-Internal-Secret": "secret-for-test"})
    assert client.get("/bug-reporting").json()["active"] is False
    assert client.put("/bug-reporting", json={"active": "false"}).status_code == 422
    state = client.put("/bug-reporting", json={"active": True}).json()
    sample = dict(EVENT, generation=state["generation"])
    for bad in [dict(sample, message="secret"), dict(sample, steps=["/private/file"]),
                dict(sample, frames=[{"path": "/private/file", "line": 1}]), dict(sample, kind=[])]:
        assert client.post("/bug-reporting/events", json=bad).status_code == 422
    assert queue.status()["pending"] == 0
    assert client.post("/bug-reporting/events", json=sample).status_code == 204
    assert queue.status()["pending"] == 1
    client.put("/bug-reporting", json={"active": False})
    client.put("/bug-reporting", json={"active": True})
    assert client.post("/bug-reporting/events", json=sample).status_code == 204
    assert queue.status()["pending"] == 0


def test_retry_persists_same_event_and_no_sensitive_python_values(tmp_path, monkeypatch):
    attempts = []

    def unavailable(_, event):
        attempts.append(event)
        raise OSError("secret network error")

    database = tmp_path / "outbox.db"
    queue = reports.Reporter(database, BUILD, "https://test.invalid/v1/reports", send=unavailable)
    queue.configure(True)
    monkeypatch.setattr(reports, "reporter", lambda: queue)
    try:
        reports.external_event({"private-input": "private-prompt"})
    except ValueError as exc:
        reports.capture_exception(exc, "api", "request")
    reports.capture_exception(TimeoutError("secret-timeout"), "api", "request")
    assert queue.status()["pending"] == 1
    assert queue.deliver_one()
    sample = attempts[0]
    assert sample["frames"][0]["path"] == "api/Python-Service/app/infra/bug_reporting.py"
    assert sample["steps"] == ["request.started"]
    assert not any(value in json.dumps(sample) for value in ["private-", str(tmp_path), "Invalid event", "secret"])
    assert queue.status()["problem"]
    restarted = reports.Reporter(database, BUILD, queue.endpoint, send=lambda _, event: attempts.append(event) or 15)
    assert not restarted.deliver_one()
    with restarted.db() as connection:
        connection.execute("UPDATE pending SET next_try=0")
    assert restarted.deliver_one() and attempts[0] == attempts[1]
    assert restarted.status()["lastIssue"] == 15 and restarted.status()["pending"] == 0


def test_restart_distinguishes_abrupt_from_graceful_exit(tmp_path):
    database = tmp_path / "outbox.db"
    subprocess.run([sys.executable, "-c", "from infra.bug_reporting import Reporter; import sys, os; "
                    "q=Reporter(sys.argv[1], 'a'*40, ''); q.start(); q.configure(True); os._exit(3)", str(database)],
                   env={**os.environ, "PYTHONPATH": str(reports.APP)}, check=False)
    restarted = reports.Reporter(database, BUILD, "")
    restarted.start()
    restarted.close()
    restarted.start()
    restarted.close()
    with restarted.db() as connection:
        events = [json.loads(row[0]) for row in connection.execute("SELECT payload FROM pending")]
    assert [(event["kind"], event["frames"]) for event in events] == [("UncleanExit", [])]


def test_disabled_reports_are_discarded_without_network(tmp_path):
    queue = reports.Reporter(tmp_path / "outbox.db", BUILD, "https://test.invalid", send=lambda *_: pytest.fail("sent after disable"))
    queue.configure(True)
    queue.capture(EVENT)
    queue.configure(False)
    queue.capture(EVENT)
    assert not queue.deliver_one()
    assert queue.status()["pending"] == 0


def test_index_failure_still_marks_job_failed_and_only_reports_product_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("SETTINGS_DB_PATH", str(tmp_path / "settings.db"))
    from index import indexing_service
    queue = reports.Reporter(tmp_path / "outbox.db", BUILD, "")
    queue.configure(True)
    monkeypatch.setattr(reports, "reporter", lambda: queue)
    monkeypatch.setattr(indexing_service.settings, "download_dir", str(tmp_path))
    for job, error in [("offline", ConnectionError("private-host")), ("unexpected", TypeError("private-input"))]:
        def broken(*args):
            raise error
        monkeypatch.setattr(indexing_service, "extract_zip_safely", broken)
        indexing_service.IndexingService().parse_and_index(job, "private-project.zip", b"private", "private-scope")
        assert json.loads((tmp_path / f"{job}.status.json").read_text())["status"] == "error"
    with queue.db() as connection:
        events = [json.loads(row[0]) for row in connection.execute("SELECT payload FROM pending")]
    assert len(events) == 1
    event = events[0]
    assert (event["component"], event["operation"], event["kind"]) == ("job", "index", "TypeError")
    assert event["frames"][0]["path"].endswith("/index/indexing_service.py")
    assert "private" not in json.dumps(event)
