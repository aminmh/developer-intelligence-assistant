"""Jira: links, the sync and what is kept (.archcore/planning/planning.spec.md clauses 5-6, 14-16, F2)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import socket

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

import runs.store as run_store
from infra import public_https
from infra.public_https import Answer, RemoteError
from planning import candidates, http, recommendation, service
from planning.jira import connection, http as jira_http, links, sync as syncing
from planning.jira.client import JiraClient, balanced, without_order
from planning.store import PlanningStore
from tests.planning_fixtures import item, no_evidence, seeded
from tests.planning_jira_fake import BASE, FakeJira, issue

SECRET = "s" * 32
SCREEN = "/planning/projects/shop"


@pytest.fixture(autouse=True)
def public_jira(monkeypatch):
    monkeypatch.setenv("APP_SECRETS_KEY", "k" * 40)
    monkeypatch.setattr(connection, "checked_address", lambda *_args, **_kwargs: "203.0.113.5")


@pytest.fixture
def store(tmp_path) -> PlanningStore:
    found = seeded(tmp_path / "planning.sqlite")
    connect(found)
    return found


def connect(store, keys=("SHOP",), token="t0ken", base=BASE):
    connection.save(store, "shop", base_url=base, username="", token=token, keys=list(keys), actor="ada")


def link(store, url: str):
    kind, ref = links.parse(url, BASE)
    store.insert("planning_jira_links", {"link_id": f"pjl_{kind}{ref}"[:30], "project_id": "shop", "kind": kind, "ref": ref, "label": "x", "jql": "x", "url": url, "created_by": "o",
                                         "created_at": "2027-01-01"})


def run(store, jira, full=True):
    return syncing.sync(store, "shop", connection.client_for(store, "shop", send=jira), full=full)


def stored(store) -> dict[str, dict]:
    return {row["issue_key"]: row for row in store.rows("planning_jira_issues", "shop")}


# ---- links -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path, expected", [
    ("/secure/RapidBoard.jspa?rapidView=12&projectKey=SHOP", ("board", "12")), ("/projects/SHOP/boards/12", ("board", "12")), ("/issues/?filter=77", ("filter", "77")),
    ("/issues/?jql=project%20%3D%20SHOP", ("search", "project = SHOP")), ("/projects/SHOP/versions/300", ("release", "300")), ("/browse/SHOP-9", ("epic", "SHOP-9"))])
def test_a_link_is_recognized(path, expected):
    assert links.parse(BASE + path, BASE) == expected


@pytest.mark.parametrize("url, message", [
    ("https://jira.example.com.evil.io/jira/browse/SHOP-1", "another server"), ("https://jira.example.com:8443/jira/browse/SHOP-1", "another server"), ("http://jira.example.com/jira/browse/SHOP-1", "another server"),
    ("https://jira.example.com/other/browse/SHOP-1", "another server"), ("https://jira.example.com/jirafake/browse/SHOP-1", "another server"), ("javascript:alert(1)", "not a link"), ("SHOP-1", "not a link"),
    (f"{BASE}/secure/PortfolioPlanView.jspa?id=5", "export it as CSV"), (f"{BASE}/plans/5", "export it as CSV"), (f"{BASE}/secure/Dashboard.jspa", "DIA can read links to"),
    (f"{BASE}/issues/?jql=a)%20OR%20(b", "can't read this search")])
def test_other_links_are_refused_with_what_to_do(url, message):
    with pytest.raises(links.LinkRefused, match=message):
        links.parse(url, BASE)


def test_no_query_can_leave_the_allowed_projects():
    for jql in ("a = 1) OR (project = SECRET", 'text ~ "x', "a ) (", "text ~ 'a\\' OR 1"):
        assert not balanced(jql), jql
    assert balanced('text ~ "a \\") b" AND (x = 1)')
    assert without_order('text ~ "order by mail" ORDER BY Rank') == 'text ~ "order by mail"'
    assert without_order("order by created") == "key is not EMPTY" and without_order("reorder = 1") == "reorder = 1"
    jira = FakeJira(issue("SHOP-1"), issue("SECRET-1"))
    client = JiraClient(BASE, "t0ken", projects=["SHOP"], send=jira)
    assert [row["key"] for row in client.search("project = SECRET order by key")] == ["SHOP-1"]
    assert jira.searches[0]["jql"] == "project in (SHOP) AND (project = SECRET) ORDER BY key ASC"
    for call in (lambda: client.issue("SECRET-1", ("summary",)), lambda: client.assign("SECRET-1", "ann")):
        with pytest.raises(RemoteError, match="not in a Jira project"):
            call()


# ---- sync ------------------------------------------------------------------------------------------------------------

def test_the_sync_keeps_what_ranking_needs_and_no_text(store):
    link(store, f"{BASE}/projects/SHOP/boards/12")
    jira = FakeJira(issue("SHOP-1", "Search", "3", assignee="ann", points=5, epic="SHOP-9", blocked_by=["SHOP-2", "SHOP-3:6"], components=[{"name": "web"}],
                          changes=[("2026-12-02T10:00:00.000+0100", "status", "1", "3"), ("2026-12-01T10:00:00.000+0000", "assignee", None, "ann")]))
    jira.page = 1
    jira.issues |= {f"SHOP-{number}": issue(f"SHOP-{number}") for number in (2, 3)}
    assert run(store, jira) == {"issues": 3, "left_out": 0, "failed_links": 0}
    row = stored(store)["SHOP-1"]
    assert (row["title"], row["category"], row["assignee"], row["points"], row["epic_key"], row["priority"]) == ("Search", "indeterminate", "ann", 5.0, "SHOP-9", "medium")
    assert json.loads(row["history_json"]) == [["2026-12-01T10:00:00+00:00", "assignee", None, "ann"], ["2026-12-02T09:00:00+00:00", "status", "1", "3"]]
    assert "About" not in json.dumps(row) and all("description" not in body["fields"] and "comment" not in body["fields"] for body in jira.searches)
    assert connection.read(store, "shop")["last_error"] is None and store.rows("planning_jira_links", "shop")[0]["label"] == "Shop board"


def test_an_issue_named_later_is_read_at_the_next_sync(store):
    jira = FakeJira(issue("SHOP-1"))
    run(store, jira)
    assert jira.searches == []
    from planning import roadmaps
    roadmaps.apply(store, "shop", [item("Search", jira_key="SHOP-1")], roadmap_id=None, version=0, name="n", filename="f", actor="olga")
    run(store, jira, full=False)
    assert "key in (SHOP-1)" in jira.searches[-1]["jql"] and "updated >= -15m" not in jira.searches[-1]["jql"] and set(stored(store)) == {"SHOP-1"}


def test_an_issue_with_a_security_level_is_left_out_and_removed_later(store):
    link(store, f"{BASE}/issues/?filter=77")
    jira = FakeJira(issue("SHOP-1"), issue("SHOP-2", security={"name": "Board only"}))
    assert run(store, jira)["left_out"] == 1 and set(stored(store)) == {"SHOP-1"}
    jira.issues["SHOP-1"]["fields"]["security"] = {"name": "Board only"}
    run(store, jira, full=False)
    assert stored(store) == {}


def test_finished_issues_go_after_180_days_and_lost_ones_with_the_next_full_sync(store):
    link(store, f"{BASE}/issues/?filter=77")
    old = (datetime.now(timezone.utc) - timedelta(days=181)).isoformat()
    recent = (datetime.now(timezone.utc) - timedelta(days=170)).isoformat()
    jira = FakeJira(issue("SHOP-1", state="6", resolutiondate=old), issue("SHOP-2", state="6", resolutiondate=recent), issue("SHOP-3", updated=old))
    run(store, jira)
    assert set(stored(store)) == {"SHOP-2", "SHOP-3"}, "open work stays however old it is"
    assert "updated >= -180d" in jira.searches[0]["jql"]
    del jira.issues["SHOP-3"]
    run(store, jira, full=False)
    assert "AND updated >= -15m" in jira.searches[-1]["jql"]
    assert "SHOP-3" in stored(store)
    run(store, jira)
    assert set(stored(store)) == {"SHOP-2"}


def test_a_link_that_fails_keeps_its_rows_and_says_why(store):
    link(store, f"{BASE}/issues/?filter=77")
    link(store, f"{BASE}/projects/SHOP/versions/300")
    jira = FakeJira(issue("SHOP-1"))
    run(store, jira)
    jira.refuse = {"/filter/77": Answer(404, {}, None)}
    jira.issues = {"SHOP-2": issue("SHOP-2")}
    assert run(store, jira)["failed_links"] == 1
    assert set(stored(store)) == {"SHOP-1", "SHOP-2"}
    by_kind = {row["kind"]: row["error"] for row in store.rows("planning_jira_links", "shop")}
    assert "can't see it" in by_kind["filter"] and by_kind["release"] is None
    assert "can't see it" in connection.read(store, "shop")["last_error"]


def test_an_unreachable_jira_keeps_everything(store):
    link(store, f"{BASE}/issues/?filter=77")
    jira = FakeJira(issue("SHOP-1"))
    run(store, jira)
    seen = connection.read(store, "shop")["last_sync_at"]

    def down(*_args):
        raise RemoteError("unreachable", "The server could not be reached.")
    with pytest.raises(RemoteError):
        run(store, down)
    after = connection.read(store, "shop")
    assert set(stored(store)) == {"SHOP-1"} and after["last_sync_at"] == seen and after["last_error"] == "The server could not be reached."


def test_a_refused_token_is_not_tried_again_by_itself(store, monkeypatch):
    jira = FakeJira()
    jira.token = "Bearer other"
    with pytest.raises(RemoteError, match="refused the token"):
        run(store, jira)
    started = []
    monkeypatch.setattr(jira_http, "PlanningStore", lambda: store)
    monkeypatch.setattr(jira_http, "start_sync", lambda _store, project, full: started.append(project))
    store.update("planning_jira", "project_id", "shop", "shop", {"last_try_at": "2020"})
    jira_http.sync_due()
    assert started == []
    connect(store)
    jira_http.sync_due()
    assert started == ["shop"]


def test_the_token_is_encrypted_for_its_address(store):
    raw = store.rows("planning_jira", "shop")[0]
    assert "t0ken" not in json.dumps(raw) and "token" not in json.dumps(connection.read(store, "shop"))
    link(store, f"{BASE}/issues/?filter=77")
    connect(store, keys=["SHOP", "web"], token="")
    assert connection.read(store, "shop")["project_keys"] == ["SHOP", "WEB"] and store.rows("planning_jira_links", "shop"), "the token and links stay"
    with pytest.raises(ValueError, match="Enter the token"):
        connect(store, token="", base="https://evil.example.com")
    store.update("planning_jira", "project_id", "shop", "shop", {"base_url": "https://evil.example.com"})
    with pytest.raises(RemoteError, match="can no longer be read"):
        connection.client_for(store, "shop")
    connect(store, base="https://new.example.com")
    assert store.rows("planning_jira_links", "shop") == []
    for wrong in ("http://jira.example.com", "https://u:p@jira.example.com", "https://jira.example.com/?a=1", "jira.example.com"):
        with pytest.raises(ValueError):
            connection.normalize_address(wrong)


# ---- outbound requests -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("address, public, private", [("93.184.216.34", True, True), ("10.0.0.5", False, True), ("127.0.0.1", False, False), ("169.254.169.254", False, False),
                                                      ("::1", False, False), ("::ffff:127.0.0.1", False, False), ("::ffff:10.0.0.5", False, True), ("0.0.0.0", False, False)])
def test_only_allowed_addresses_are_contacted(monkeypatch, address, public, private):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: [(0, 0, 0, "", (address, 443))])
    for allow, expected in ((False, public), (True, private)):
        if expected:
            assert public_https.checked_address("jira.example.com", 443, private=allow) == address
        else:
            with pytest.raises(RemoteError, match="private or local"):
                public_https.checked_address("jira.example.com", 443, private=allow)


def test_the_connection_goes_to_the_checked_address(monkeypatch):
    answers = iter(["93.184.216.34", "127.0.0.1"])
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: [(0, 0, 0, "", (next(answers), 443))])
    seen = []

    def connect_to(address, _timeout):
        seen.append(address)
        raise OSError("stop")
    monkeypatch.setattr(socket, "create_connection", connect_to)
    with pytest.raises(RemoteError, match="could not be reached"):
        public_https.transport()("GET", "https://jira.example.com/x", {})
    assert seen == [("93.184.216.34", 443)]


# ---- ranking with Jira -----------------------------------------------------------------------------------------------

def test_jira_joins_the_list_once_per_key(tmp_path):
    store = seeded(tmp_path / "p.sqlite", item("Search", jira_key="SHOP-1"), item("Shipped", jira_key="SHOP-2"), item("Own", jira_key="OTHER-1"))
    connect(store)
    link(store, f"{BASE}/issues/?filter=77")
    jira = FakeJira(issue("SHOP-1", "Search in Jira", points=3, priority={"name": "Highest"}), issue("SHOP-2", state="6"), issue("SHOP-3", "Blocked", blocked_by=["SHOP-1"]),
                    issue("SHOP-4", "Free", blocked_by=["SHOP-2:6"], epic="SHOP-9", duedate="2027-01-20"), issue("SHOP-9", "The epic"))
    run(store, jira)
    assert "key in (SHOP-1, SHOP-2)" in jira.searches[0]["jql"], "issues that the roadmap names are read too, inside the allowed projects"
    ranking = candidates.build(store, "shop", today=date(2027, 1, 10), evidence=no_evidence)
    rows = {row["title"]: row for row in ranking["rows"]}
    assert set(rows) == {"Search", "Own", "Blocked", "Free"}, "what Jira calls done and the epic itself are left out"
    assert (rows["Search"]["size"], rows["Search"]["priority"], rows["Search"]["jira_url"]) == ("3p", "highest", f"{BASE}/browse/SHOP-1")
    assert rows["Own"]["jira_url"] is None and rows["Blocked"]["waits"] == "It waits for SHOP-1 in Jira." and rows["Free"]["waits"] is None
    assert rows["Free"]["due_on"] == "2027-01-20" and ranking["coverage"]["jira"]["status"] == "ok"


def test_a_rejection_survives_when_the_task_joins_the_roadmap(tmp_path):
    store = seeded(tmp_path / "p.sqlite")
    connect(store)
    link(store, f"{BASE}/issues/?filter=77")
    run(store, FakeJira(issue("SHOP-1", "Search"), issue("SHOP-2")))
    service.recommend(store, "shop", actor="olga", on=date(2027, 1, 10), evidence=no_evidence)
    service.decide(store, "shop", service.view(store, "shop")["recommendation_id"], "jira:SHOP-1", "reject", actor="olga", reason="No")
    from planning import roadmaps
    roadmaps.apply(store, "shop", [item("Search", jira_key="SHOP-1")], roadmap_id=None, version=0, name="n", filename="f", actor="olga")
    assert [row["title"] for row in candidates.build(store, "shop", today=date(2027, 1, 10), evidence=no_evidence)["rows"]] == ["SHOP-2"]


def test_descriptions_go_into_one_prompt_and_are_not_stored(store, monkeypatch):
    link(store, f"{BASE}/issues/?filter=77")
    jira = FakeJira(issue("SHOP-1", description="Call ann@example.com about the cart"), issue("SHOP-2"))
    run(store, jira)
    jira.issues["SHOP-2"]["fields"]["security"] = {"name": "secret"}
    monkeypatch.setattr("runtime.llm.remote_configured", lambda: True)
    monkeypatch.setattr(service, "_descriptions", lambda *args, original=service._descriptions: original(*args))
    monkeypatch.setattr(connection, "transport", None, raising=False)
    monkeypatch.setattr("planning.jira.connection.client_for", lambda s, p, original=connection.client_for: original(s, p, send=jira))
    prompts = []

    def model(prompt, **_options):
        prompts.append(prompt)
        return json.dumps({"summary": "S"}), "m", "remote"
    service.recommend(store, "shop", actor="o", model_call=model, on=date(2027, 1, 10), evidence=no_evidence)
    assert prompts == [] and not any("description" in body["fields"] for body in jira.searches), "without consent no description is read"
    store.set_model_consent("shop", True, actor="ada")
    service.recommend(store, "shop", actor="o", model_call=model, on=date(2027, 1, 10), evidence=no_evidence)
    assert "about the cart" in prompts[0] and "ann@example.com" not in prompts[0] and "About SHOP-2" not in prompts[0]
    assert b"about the cart" not in store.path.read_bytes()
    assert recommendation.MAX_CANDIDATES == 25


# ---- endpoints -------------------------------------------------------------------------------------------------------

class _Inline:
    def __init__(self, target, name=None, daemon=None, args=()):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


@pytest.fixture
def web(tmp_path, monkeypatch):
    store, runs, jira = PlanningStore(tmp_path / "planning.sqlite"), run_store.RunStore(tmp_path / "runs.sqlite"), FakeJira(issue("SHOP-1", "Search"))
    monkeypatch.setattr(http, "_store", lambda: store)
    monkeypatch.setattr(jira_http, "_store", lambda: store)
    monkeypatch.setattr(run_store, "default_store", lambda: runs)
    monkeypatch.setattr(jira_http.threading, "Thread", _Inline)
    monkeypatch.setattr(jira_http, "_client", lambda s, p: connection.client_for(s, p, send=jira))
    monkeypatch.setattr(connection, "check", lambda s, p, original=connection.check: original(s, p, send=jira))
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    app = FastAPI()
    app.include_router(http.router)
    app.include_router(jira_http.router)
    client = TestClient(app)
    client.headers.update({"x-internal-secret": SECRET, "x-user-id": "ada"})
    client.jira, client.store = jira, store
    return client


def test_connecting_checking_and_linking(web):
    body = {"base_url": BASE + "/", "token": "t0ken", "project_keys": ["shop"]}
    assert web.post(f"{SCREEN}/jira/links", json={"url": f"{BASE}/browse/SHOP-1"}).status_code == 409
    saved = web.put(f"{SCREEN}/jira", json=body)
    assert saved.status_code == 200 and "t0ken" not in saved.text and "token" not in saved.json()["jira"]
    steps = web.post(f"{SCREEN}/jira/check").json()["steps"]
    assert [row["state"] for row in steps] == ["passed"] * 5 and "9.12.4" in steps[0]["detail"] and "with its history" in steps[4]["detail"]
    assert all(method == "GET" or path.endswith("/search") for method, path, _body in web.jira.calls), "the check writes nothing"
    added = web.post(f"{SCREEN}/jira/links", json={"url": f"{BASE}/projects/SHOP/boards/12"}).json()["jira"]
    assert (added["links"][0]["label"], added["links"][0]["issues"], added["issues"], added["syncing"]) == ("Shop board", 1, 1, False)
    assert web.post(f"{SCREEN}/jira/links", json={"url": f"{BASE}/projects/SHOP/boards/12"}).status_code == 409
    assert "export it as CSV" in web.post(f"{SCREEN}/jira/links", json={"url": f"{BASE}/plans/4"}).json()["detail"]
    assert web.get(SCREEN).json()["jira"]["links"][0]["kind"] == "board"
    assert web.delete(f"{SCREEN}/jira/links/{added['links'][0]['link_id']}").status_code == 204
    assert stored(web.store) == {}
    assert web.delete(f"{SCREEN}/jira").status_code == 204 and web.get(SCREEN).json()["jira"] is None


def test_a_failing_check_says_which_step(web):
    web.put(f"{SCREEN}/jira", json={"base_url": BASE, "token": "wrong", "project_keys": ["SHOP"]})
    steps = web.post(f"{SCREEN}/jira/check").json()["steps"]
    assert steps[-1]["state"] == "failed" and "refused the token" in steps[-1]["detail"]
    for keys in ([], ["shop) or (1=1"], ["A" * 30]):
        assert web.put(f"{SCREEN}/jira", json={"base_url": BASE, "token": "x", "project_keys": keys}).status_code == 400
