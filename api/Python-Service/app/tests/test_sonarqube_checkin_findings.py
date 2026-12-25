"""SonarQube findings for Check-ins: a read-only issue list through the analyzer worker.

Check-ins is where the developer reads SonarQube next to Sentry issues; the setup moved there from Code quality.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from analyzer_worker import client as worker_client
from analyzer_worker.settings import ExternalAnalyzerError, ExternalAnalyzerSettingsStore
from code_quality import http, remote_worker
from code_quality.external_analyzers import list_sonarqube_issues

SECRET = "s" * 32
SERVER = "https://sonar.example.test"


def _issue(key: str, **extra) -> dict:
    return {"key": key, "rule": "python:S1481", "severity": "MAJOR", "type": "CODE_SMELL", "status": "OPEN",
            "component": "shop:src/app.py", "line": 7, "message": "Remove this unused variable.",
            "tags": ["unused"], "creationDate": "2026-12-01T10:00:00+0000", **extra}


def test_issues_are_read_open_only_worst_first_and_normalized(monkeypatch):
    calls = []

    def sonar_json(_server, _token, path, query):
        calls.append((path, query))
        return {"issues": [_issue("a"), {"key": "no-message", "message": " "}, _issue("b", line=None, type="BUG")],
                "paging": {"total": 2}}

    monkeypatch.setattr("code_quality.external_analyzers._sonar_json", sonar_json)
    monkeypatch.setattr("code_quality.external_analyzers._sonar_server_version", lambda *_: "10.8.0")
    result = list_sonarqube_issues(SERVER, "shop", "token")
    assert calls == [("issues/search", {"componentKeys": "shop", "resolved": "false", "s": "SEVERITY", "asc": "false",
                                        "p": 1, "ps": 100})]
    assert [issue["key"] for issue in result["issues"]] == ["a", "b"]
    assert result["issues"][0] == {"key": "a", "rule": "python:S1481", "severity": "major", "type": "code_smell",
                                   "status": "open", "file": "src/app.py", "line": 7,
                                   "message": "Remove this unused variable.", "tags": ["unused"],
                                   "created_at": "2026-12-01T10:00:00+0000"}
    assert result["issues"][1]["line"] is None and result["issues"][1]["type"] == "bug"
    assert result["total"] == 2 and result["truncated"] is False and result["server_version"] == "10.8.0"


def test_issue_list_is_bounded_and_says_when_truncated(monkeypatch):
    pages = []

    def sonar_json(_server, _token, _path, query):
        pages.append(query["p"])
        return {"issues": [_issue(f"{query['p']}-{n}") for n in range(100)], "paging": {"total": 950}}

    monkeypatch.setattr("code_quality.external_analyzers._sonar_json", sonar_json)
    monkeypatch.setattr("code_quality.external_analyzers._sonar_server_version", lambda *_: "10.8.0")
    result = list_sonarqube_issues(SERVER, "shop", "token")
    assert pages == [1, 2] and len(result["issues"]) == 200
    assert result["total"] == 950 and result["truncated"] is True


@pytest.mark.parametrize(("key", "token"), [("bad key!", "token"), ("shop", " ")])
def test_issue_list_rejects_bad_key_or_token(key, token):
    with pytest.raises(ExternalAnalyzerError):
        list_sonarqube_issues(SERVER, key, token)


def test_worker_issue_result_is_validated(monkeypatch):
    good = {"schema_version": 1, "status": "ready", "project_key": "shop", "server_version": "10.8.0",
            "issues": [_issue("a")], "total": 1, "truncated": False}
    sent = []
    monkeypatch.setattr(worker_client, "request_worker",
                        lambda target, method, path, body, timeout: sent.append((path, body)) or good)
    result = remote_worker.list_sonarqube_issues({"endpoint": "x"}, SERVER, "shop", "token")
    assert sent[0][0] == "/v1/sonarqube/issues" and result["issues"] == good["issues"]
    monkeypatch.setattr(worker_client, "request_worker", lambda *a, **k: {**good, "project_key": "other"})
    with pytest.raises(worker_client.RemoteWorkerError):
        remote_worker.list_sonarqube_issues({"endpoint": "x"}, SERVER, "shop", "token")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    store = ExternalAnalyzerSettingsStore(tmp_path / "external.sqlite")
    monkeypatch.setattr(http, "ExternalAnalyzerSettingsStore", lambda: store)
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    app = FastAPI()
    app.include_router(http.router)
    test_client = TestClient(app)
    test_client.headers.update({"x-internal-secret": SECRET, "x-user-id": "amin"})
    test_client.store = store
    return test_client


URL = "/code-quality/projects/pizza/external-analyzers/sonarqube/issues"


def test_findings_route_needs_the_internal_secret_and_a_token(client):
    assert client.post(URL, json={"sonarqube_token": "t"}, headers={"x-internal-secret": "wrong"}).status_code == 401
    assert client.post(URL, json={}).status_code == 422
    assert client.post(URL, json={"sonarqube_token": "t", "server_url": "https://evil.test"}).status_code == 422


def test_findings_route_reads_the_saved_server_through_the_saved_worker(client, monkeypatch):
    unconfigured = client.post(URL, json={"sonarqube_token": "t"})
    assert unconfigured.status_code == 422 and "project key" in unconfigured.json()["detail"]
    client.store.save("pizza", {
        "sonarqube": {"enabled": False, "server_url": SERVER, "project_key": "shop"},
        "worker": {"enabled": False, "endpoint": "https://worker.example.test:9443",
                   "certificate_sha256": "a" * 64}})
    seen = {}

    def fake(target, server, key, token):
        seen.update(target=target, server=server, key=key, token=token)
        return {"schema_version": 1, "status": "ready", "issues": [], "total": 0, "truncated": False}

    monkeypatch.setattr(http, "list_worker_sonarqube_issues", fake)
    response = client.post(URL, json={"sonarqube_token": "t"})
    assert response.status_code == 200 and response.json()["total"] == 0
    assert seen["key"] == "shop" and seen["token"] == "t" and seen["target"]["source_transfer_consent"] is False
    assert seen["target"]["certificate_sha256"] == "a" * 64
