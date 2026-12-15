"""The in-product framework release check (decision 6 of framework-plugins-declare-verified-version-ranges).

Recorded registry responses and a fake knowledge lookup: no network.
"""

from __future__ import annotations

import threading
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent import default_registry
from framework_updates import check, service

P = "https://repo.packagist.org/p2/{}.json"
N = "https://registry.npmjs.org/{}"


def _packagist(package, versions, repo):
    return {"packages": {package: [{"name": package, "version": v, "source": {"url": f"https://github.com/{repo}.git"}}
                                   for v in versions]}}


RECORDED = {
    P.format("laravel/framework"): _packagist("laravel/framework", ["v13.47.0", "v13.46.0", "v14.0.0-RC1"], "laravel/framework"),
    P.format("symfony/framework-bundle"): _packagist("symfony/framework-bundle", ["v8.2.1"], "symfony/framework-bundle"),
    P.format("symfony/symfony"): _packagist("symfony/symfony", ["v8.2.1"], "symfony/symfony"),
    P.format("symfony/http-kernel"): _packagist("symfony/http-kernel", ["v8.2.1"], "symfony/http-kernel"),
    N.format("vue"): {"versions": {"3.5.47": {}}, "repository": {"url": "git+https://github.com/vuejs/core.git"}},
    N.format("@angular%2Fcore"): {"versions": {"22.3.3": {}, "15.2.10": {}}, "repository": {"url": "https://github.com/angular/angular"}},
}


def fetch(responses):
    def get(url):
        if url not in responses:
            raise urllib.error.HTTPError(url, 503, "Service Unavailable", {}, None)
        return responses[url]
    return get


class Store:
    def __init__(self):
        self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


@pytest.fixture(scope="module")
def registry():
    return default_registry()


# -- the check ------------------------------------------------------------------------------------------

def test_check_rows_and_statuses(registry):
    calls = []

    def lookup(package, verified, target, repository, sources):
        calls.append((package, verified, target, repository, [s.repository for s in sources]))
        if package == "laravel/framework":
            return {"excerpts": [{"section": "Middleware", "line": 9, "truncated": False,
                                  "path_or_url": "https://github.com/laravel/framework/blob/v13.47.0/CHANGELOG.md",
                                  "text": "Fix `Illuminate\\Auth\\Middleware\\Authenticate` redirects; update docs."},
                                 {"section": "Other", "line": 20, "text": "Update the queue worker.",
                                  "path_or_url": "https://github.com/laravel/framework/blob/v13.47.0/CHANGELOG.md"}],
                    "reasons": ["The upload does not include the installed copy (vendor/laravel/framework)."]}
        return {"excerpts": [], "reasons": [f"{repository} has no upgrade notes."]}

    report = check.run_check(registry, fetch(RECORDED), lookup, fetch_text=lambda url: None)
    rows = {row["package"]: row for row in report["packages"]}
    assert report["schema"] == "framework-check-1" and report["checked_at"]
    assert (rows["laravel/framework"]["newest"], rows["laravel/framework"]["verified"],
            rows["laravel/framework"]["status"]) == ("13.47.0", "13.46.0", "newer")
    assert rows["symfony/framework-bundle"]["status"] == "verified"
    assert rows["vue"]["status"] == "verified"
    assert rows["@angular/core"]["status"] == "outside_range" and rows["@angular/core"]["newest"] == "22.3.3"
    assert rows["react"]["status"] == "not_checked" and "503" in rows["react"]["reason"]     # never reported as current

    notes = {item["framework"]: item for item in report["frameworks"]}
    assert set(notes) == {"laravel", "angular"}
    laravel = notes["laravel"]
    assert (laravel["from"], laravel["to"]) == ("13.46.0", "13.47.0")
    assert [s["mentions"] for s in laravel["notes"]["sections"]] == [["Illuminate\\Auth\\Middleware\\Authenticate"]]
    assert laravel["notes"]["sections"][0]["citation"].endswith("CHANGELOG.md#L9")
    assert laravel["notes"]["reasons"] == []                     # the missing-upload note is not news
    assert ("laravel/framework", "13.46.0", "13.47.0", "laravel/framework", ["laravel/docs"]) in calls
    assert notes["angular"]["notes"]["reasons"] == ["@angular/core: angular/angular has no upgrade notes."]


def test_check_registry_without_stable_release_is_not_checked(registry):
    responses = {**RECORDED, P.format("laravel/framework"): _packagist("laravel/framework", ["dev-main"], "laravel/framework")}
    rows = {row["package"]: row for row in check.run_check(registry, fetch(responses), lambda *a: {"excerpts": []})["packages"]}
    assert rows["laravel/framework"]["status"] == "not_checked" and "no stable release" in rows["laravel/framework"]["reason"]


# -- settings, schedule and runs ------------------------------------------------------------------------

def test_service_frequency_and_next_run():
    store = Store()
    assert service.get_settings(store)["frequency"] == "off" and service.next_run_at(service.get_settings(store)) is None
    with pytest.raises(service.FrameworkCheckError):
        service.set_frequency("hourly", store)
    service.set_frequency("weekly", store)
    assert service.get_settings(store)["frequency"] == "weekly"
    last = datetime(2026, 12, 1, tzinfo=timezone.utc)
    store.data[service.STORE_KEY]["last_run_at"] = last.isoformat()
    assert service.next_run_at(service.get_settings(store)) == (last + timedelta(days=7)).isoformat()
    store.data[service.STORE_KEY]["last_error"] = "The check failed (TimeoutError)."
    assert service.next_run_at(service.get_settings(store)) == (last + service.RETRY_AFTER).isoformat()


def test_service_run_if_due_keeps_the_report_and_records_failures():
    store, runs = Store(), []
    report = {"schema": "framework-check-1", "packages": [], "frameworks": []}
    now = datetime(2026, 12, 15, tzinfo=timezone.utc)

    assert service.run_if_due(store, lambda: runs.append(1) or report, now) is False      # off: never runs
    service.set_frequency("daily", store)
    assert service.run_if_due(store, lambda: runs.append(1) or report, now) is True
    assert service.latest_report(store) == {**report, "trigger": "scheduled"} and runs == [1]
    assert service.get_settings(store)["last_trigger"] == "scheduled"
    assert service.run_if_due(store, lambda: runs.append(1) or report) is False           # ran today already

    def failing():
        raise TimeoutError("packagist")

    with pytest.raises(TimeoutError):
        service.run("manual", store, failing)
    settings = service.get_settings(store)
    assert settings["last_error"] == "The check failed (TimeoutError)." and settings["last_trigger"] == "manual"
    assert service.latest_report(store)["trigger"] == "scheduled"                         # the last good report stays


def test_service_one_check_at_a_time():
    store, gate, done = Store(), threading.Event(), threading.Event()

    def slow():
        gate.wait(5)
        done.set()
        return {"packages": [], "frameworks": []}

    thread = service.start("manual", store, slow)
    assert service.status(store)["running"] is True
    with pytest.raises(service.FrameworkCheckBusy):
        service.start("manual", store, slow)
    with pytest.raises(service.FrameworkCheckBusy):
        service.run("manual", store, slow)
    gate.set()
    thread.join(5)
    assert done.is_set() and service.status(store)["running"] is False
    assert service.latest_report(store)["trigger"] == "manual"


# -- the API --------------------------------------------------------------------------------------------

def test_router_requires_the_secret_and_a_global_admin(monkeypatch):
    from infra.settings import settings
    from routers import framework_updates

    store = Store()
    monkeypatch.setattr(service, "_store", lambda given=None: store)
    started = []
    monkeypatch.setattr(service, "start", lambda trigger, *a, **k: started.append(trigger))
    app = FastAPI()
    app.include_router(framework_updates.router)
    client = TestClient(app)
    secret = {"X-Internal-Secret": settings.internal_secret}
    admin = {**secret, "X-Global-Admin": "true"}

    assert client.get("/framework-updates").status_code == 401
    body = client.get("/framework-updates", headers=secret).json()
    assert body["settings"]["frequency"] == "off" and body["frequencies"] == ["off", "daily", "weekly", "monthly"]
    assert body["report"] is None and body["running"] is False

    assert client.put("/framework-updates/settings", json={"frequency": "weekly"}, headers=secret).status_code == 403
    assert client.put("/framework-updates/settings", json={"frequency": "hourly"}, headers=admin).status_code == 422
    assert client.put("/framework-updates/settings", json={"frequency": "weekly", "x": 1}, headers=admin).status_code == 422
    saved = client.put("/framework-updates/settings", json={"frequency": "monthly"}, headers=admin)
    assert saved.status_code == 200 and saved.json()["settings"]["frequency"] == "monthly"

    assert client.post("/framework-updates/check", headers=secret).status_code == 403
    assert client.post("/framework-updates/check", headers=admin).status_code == 202 and started == ["manual"]
