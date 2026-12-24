"""Data checks belong to one project, run only as confirmed, and store a run only with the helper's signature."""
import sqlite3
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from data_checks import http
from data_checks.model import parse_check
from data_checks.receipts import sign
from data_checks.store import Conflict, DataCheckStore

SECRET = "s" * 40
ORIGIN = "https://dia.example"
DEFINITION = {"kind": "range", "namespace": "shop", "table": "orders", "columns": ["discount"],
              "parameters": {"minimum": {"type": "integer", "value": "0"}, "time_column": "updated_at"}}
OTHER = {**DEFINITION, "columns": ["total"]}


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    result = DataCheckStore(tmp_path / "data_checks.sqlite")
    monkeypatch.setattr(http, "_store", lambda: result)
    return result


@pytest.fixture
def client(store):
    app = FastAPI()
    app.include_router(http.router)
    return TestClient(app, headers={"X-Internal-Secret": SECRET, "X-User-Id": "alice", "X-Application-Origin": ORIGIN})


BASE = "/data-checks/projects/shop"


def create(client, definition=DEFINITION, project="shop", confirm=True):
    answer = client.post(f"/data-checks/projects/{project}/checks", json={"definition": definition, "origin": "manual"})
    assert answer.status_code == 201, answer.text
    check = answer.json()["check"]
    if confirm:
        path = f"/data-checks/projects/{project}/checks/{check['check_id']}/status"
        check = client.put(path, json={"status": "confirmed", "version": 1}).json()["check"]
    return check


def signed(check, *, secret=SECRET, summary=None, provenance=None, **changes):
    envelope = {
        "operation": "check", "sub": "alice", "origin": ORIGIN, "expires_at": int(time.time()) + 100,
        "summary": {"kind": "summary", "rows_checked": 10, "bad_rows": 2, "earliest": "2026-12-01 10:00:00",
                    "latest": "2026-12-02 10:00:00.5", **(summary or {})},
        "provenance": {"project_id": check["project_id"], "check_sha256": check["digest"], "environment": "local",
                       "host_id": "a" * 64, "container_id": "b" * 64, "image_id": "sha256:c", "engine": "mysql",
                       "engine_version": "8.0.40", "database": "shop", "ran_at": "2026-12-24T10:00:00+00:00",
                       **(provenance or {})}, **changes}
    return {**envelope, "receipt": sign(envelope, secret)}


def run_count(store):
    with sqlite3.connect(store.path) as db:
        return db.execute("SELECT count(*) FROM data_check_runs").fetchone()[0]


def test_only_the_web_server_and_a_named_user_get_in(client):
    assert client.get(f"{BASE}/checks", headers={"X-Internal-Secret": "wrong"}).status_code == 401
    body = {"definition": DEFINITION, "origin": "manual"}
    assert client.post(f"{BASE}/checks", json=body, headers={"X-User-Id": ""}).status_code == 422


def test_a_new_check_is_a_draft_with_its_origin_and_sources(client):
    source = {"file": "src/totals", "line": 12, "symbol": "discount"}
    body = {"definition": DEFINITION, "origin": "drafted_by_ai", "source_references": [source]}
    check = client.post(f"{BASE}/checks", json=body).json()["check"]
    assert (check["status"], check["version"], check["origin"]) == ("draft", 1, "drafted_by_ai")
    assert check["source_references"] == [source]
    assert check["digest"] == parse_check(DEFINITION).digest()


@pytest.mark.parametrize("body", [
    {"definition": {**DEFINITION, "sql": "SELECT 1"}, "origin": "manual"},
    {"definition": DEFINITION, "origin": "manual", "sql": "SELECT 1"},
    {"definition": DEFINITION, "origin": "manual", "status": "confirmed"},
    {"definition": "SELECT 1", "origin": "manual"},
])
def test_no_endpoint_takes_sql_or_a_confirmed_check(client, store, body):
    assert client.post(f"{BASE}/checks", json=body).status_code == 422
    assert store.list("shop") == []


def test_checks_are_listed_by_table(client):
    create(client)
    invoice = create(client, {**DEFINITION, "table": "invoices"})
    found = client.get(f"{BASE}/checks", params={"namespace": "shop", "table": "invoices"}).json()["checks"]
    assert [item["check_id"] for item in found] == [invoice["check_id"]]
    assert len(client.get(f"{BASE}/checks").json()["checks"]) == 2


def test_a_check_for_any_database_is_listed_with_each(client):
    check = create(client, {**DEFINITION, "namespace": None})
    assert check["definition"]["namespace"] is None
    for name in ("shop", "shop_staging"):
        found = client.get(f"{BASE}/checks", params={"namespace": name, "table": "orders"}).json()["checks"]
        assert [item["check_id"] for item in found] == [check["check_id"]]
    assert client.post(f"{BASE}/checks/{check['check_id']}/runs",
                       json=signed(check, provenance={"database": "shop_staging"})).status_code == 201


def test_another_project_cannot_reach_a_check(client, store):
    check = create(client)
    path = f"/data-checks/projects/other/checks/{check['check_id']}"
    answers = [client.get(path), client.put(path, json={"definition": OTHER, "version": 1}),
               client.put(f"{path}/status", json={"status": "dismissed", "version": 1}), client.delete(path),
               client.post(f"{path}/runs", json=signed(check, provenance={"project_id": "other"}))]
    assert [answer.status_code for answer in answers] == [404] * 5
    assert client.get("/data-checks/projects/other/checks").json() == {"checks": []}
    assert store.get("shop", check["check_id"]) == check


def test_a_change_needs_a_new_confirmation_and_dates_the_earlier_runs(client):
    check = create(client)
    path = f"{BASE}/checks/{check['check_id']}"
    assert client.post(f"{path}/runs", json=signed(check)).json()["run"]["older_version"] is False
    changed = client.put(path, json={"definition": OTHER, "version": 1}).json()["check"]
    assert (changed["status"], changed["version"]) == ("draft", 2)
    assert [run["older_version"] for run in client.get(path).json()["runs"]] == [True]
    assert client.get(f"{BASE}/checks").json()["checks"][0]["latest_run"]["older_version"] is True


def test_saving_the_same_definition_changes_nothing(client):
    check = create(client)
    answer = client.put(f"{BASE}/checks/{check['check_id']}", json={"definition": DEFINITION, "version": 1})
    assert answer.json()["check"] == check


def test_nobody_confirms_or_overwrites_a_version_they_did_not_see(client):
    check = create(client, confirm=False)
    path = f"{BASE}/checks/{check['check_id']}"
    client.put(path, json={"definition": OTHER, "version": 1})
    assert client.put(f"{path}/status", json={"status": "confirmed", "version": 1}).status_code == 409
    assert client.put(path, json={"definition": DEFINITION, "version": 1}).status_code == 409


def test_a_signed_run_is_stored_once(client, store):
    check = create(client)
    path, body = f"{BASE}/checks/{check['check_id']}/runs", signed(check)
    first, second = client.post(path, json=body), client.post(path, json=body)
    assert first.status_code == 201 and first.json() == second.json()
    run = first.json()["run"]
    assert (run["rows_checked"], run["bad_rows"], run["check_version"], run["ran_by"]) == (10, 2, 1, "alice")
    assert (run["engine"], run["database"], run["environment"], run["latest"]) == (
        "mysql", "shop", "local", "2026-12-02 10:00:00.5")
    assert "receipt" not in run and run_count(store) == 1


@pytest.mark.parametrize("changes", [
    {"secret": "x" * 40}, {"sub": "bob"}, {"origin": "https://evil.example"}, {"operation": "preview"},
    {"expires_at": int(time.time()) - 1}, {"expires_at": int(time.time()) + 9000}, {"provenance": {"project_id": "other"}},
])
def test_a_result_that_is_not_this_users_valid_result_is_refused(client, store, changes):
    check = create(client)
    assert client.post(f"{BASE}/checks/{check['check_id']}/runs", json=signed(check, **changes)).status_code == 403
    assert run_count(store) == 0


def test_a_changed_or_incomplete_result_is_refused(client, store):
    check = create(client)
    body = signed(check)
    changed = {**body, "summary": {**body["summary"], "bad_rows": 0}}
    for payload in (changed, {**body, "samples": []}, {key: body[key] for key in body if key != "receipt"},
                    {**body, "receipt": None}, {**body, "receipt": "é"}, {}):
        assert client.post(f"{BASE}/checks/{check['check_id']}/runs", json=payload).status_code == 403
    assert run_count(store) == 0


@pytest.mark.parametrize("summary", [
    {"samples": [{"id": "1"}]}, {"latest": "alice@example.com"}, {"bad_rows": 11}, {"bad_rows": -1}, {"bad_rows": "2"},
])
def test_no_row_value_fits_into_a_run(client, store, summary):
    check = create(client)
    answer = client.post(f"{BASE}/checks/{check['check_id']}/runs", json=signed(check, summary=summary))
    assert answer.status_code == 422 and "alice@" not in answer.text
    assert run_count(store) == 0


def test_a_time_is_refused_when_the_check_names_no_time_column(client, store):
    plain = {**DEFINITION, "parameters": {"minimum": DEFINITION["parameters"]["minimum"]}}
    check = create(client, plain)
    path = f"{BASE}/checks/{check['check_id']}/runs"
    assert client.post(path, json=signed(check)).status_code == 422
    assert client.post(path, json=signed(check, summary={"earliest": None, "latest": None})).status_code == 201


def test_only_a_confirmed_and_unchanged_check_gets_a_run(client, store):
    draft = create(client, confirm=False)
    assert client.post(f"{BASE}/checks/{draft['check_id']}/runs", json=signed(draft)).status_code == 409
    check = create(client)
    stale = {"check_sha256": parse_check(OTHER).digest()}
    assert client.post(f"{BASE}/checks/{check['check_id']}/runs", json=signed(check, provenance=stale)).status_code == 409
    assert run_count(store) == 0


def test_deleting_a_check_deletes_its_runs(client, store):
    check = create(client)
    path = f"{BASE}/checks/{check['check_id']}"
    client.post(f"{path}/runs", json=signed(check))
    assert client.delete(path).status_code == 204
    assert client.get(path).status_code == 404 and run_count(store) == 0


def test_no_environment_is_enabled_until_an_admin_enables_it(client):
    path = f"{BASE}/environments"
    assert client.get(path).json() == {"environments": []}
    setting = client.put(f"{path}/staging", json={"enabled": True}).json()["environment"]
    assert (setting["environment"], setting["enabled"], setting["changed_by"]) == ("staging", True, "alice")
    assert client.get("/data-checks/projects/other/environments").json() == {"environments": []}
    client.put(f"{path}/staging", json={"enabled": False})
    assert [item["enabled"] for item in client.get(path).json()["environments"]] == [False]


def test_a_failed_change_leaves_the_store_as_it_was(store):
    check = store.create("shop", parse_check(DEFINITION), origin="manual", actor="alice")
    with pytest.raises(Conflict):
        store.change("shop", check["check_id"], parse_check(OTHER), version=9, actor="bob")
    assert store.get("shop", check["check_id"]) == check


def test_the_query_of_a_check_can_be_downloaded_for_a_known_engine(client):
    check = create(client)
    path = f"{BASE}/checks/{check['check_id']}/query"
    answer = client.get(path, params={"engine": "mysql", "key": ["id"]}).json()
    assert answer["filename"].endswith(".sql") and "ORDER BY t.`id`" in answer["sql"]
    assert client.get(path, params={"engine": "oracle"}).status_code == 422
    assert client.get(path, params={"engine": "mysql", "key": ["a\\b"]}).status_code == 422
    assert client.get(path.replace("/shop/", "/other/"), params={"engine": "mysql"}).status_code == 404
