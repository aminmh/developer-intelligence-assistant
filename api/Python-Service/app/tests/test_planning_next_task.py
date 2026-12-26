"""The next task after a merge (.archcore/planning/planning.spec.md clauses 23-29, F2, F5)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import re
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from infra.public_https import Answer, RemoteError
from planning import gitlab, http, merge_http, next_task, service, team, team_http
from planning.jira import connection, sync as syncing
from planning.store import PlanningStore
from tests.planning_fixtures import no_evidence, seeded
from tests.planning_jira_fake import BASE, FakeJira, issue, status

SECRET, SCREEN = "s" * 32, "/planning/projects/shop"
WEB, API = "gitlab.example.com/shop/web", "gitlab.example.com/shop/api"


class FakeGitLab:
    """Merge requests by repository path and number."""

    def __init__(self):
        self.merges: dict[tuple[str, int], dict] = {}
        self.emails: dict[tuple[str, int], list[str]] = {}
        self.calls: list[str] = []
        self.token, self.status = "glpat", 200

    def add(self, path: str, iid: int, title: str, author: str, *, emails=(), **fields) -> None:
        self.merges[(path, iid)] = {"iid": iid, "title": title, "state": "merged", "merged_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), "source_branch": "work", "description": "",
                                    "web_url": f"https://gitlab.example.com/{path}/-/merge_requests/{iid}", "author": {"username": author, "name": author.title()}} | fields
        self.emails[(path, iid)] = list(emails)

    def __call__(self, method: str, url: str, headers: dict, _body=None) -> Answer:
        parts = urlsplit(url)
        self.calls.append(f"{method} {parts.path}")
        assert method == "GET" and parts.hostname == "gitlab.example.com"
        if headers["PRIVATE-TOKEN"] != self.token or self.status != 200:
            return Answer(self.status if self.status != 200 else 401, {}, None)
        path, rest = re.fullmatch(r"/api/v4/projects/([^/]+)/merge_requests(.*)", parts.path).groups()
        path = path.replace("%2F", "/")
        if not rest:
            assert parse_qs(parts.query).get("per_page")
            return Answer(200, {}, [row for (where, _iid), row in self.merges.items() if where == path and row["state"] == "merged"])
        iid = int(rest.split("/")[1])
        if (path, iid) not in self.merges:
            return Answer(404, {}, None)
        return Answer(200, {}, [{"author_email": email} for email in self.emails[(path, iid)]] if rest.endswith("/commits") else self.merges[(path, iid)])


@pytest.fixture(autouse=True)
def public(monkeypatch):
    monkeypatch.setenv("APP_SECRETS_KEY", "k" * 40)
    monkeypatch.setattr(connection, "checked_address", lambda *_args, **_kwargs: "203.0.113.5")


def component(name: str) -> dict:
    return {"components": [{"name": name}]}


@pytest.fixture
def jira() -> FakeJira:
    """Ann works on the web, Bob on the API. The orders screen waits for the orders endpoint."""
    return FakeJira(*(issue(f"SHOP-{number}", state="6", assignee="ann", **component("Web")) for number in (1, 2)), *(issue(f"SHOP-{number}", state="6", assignee="bob", **component("API")) for number in (3, 4)),
                    issue("SHOP-10", "Orders endpoint", "3", assignee="bob", epic="SHOP-90", **component("API")), issue("SHOP-11", "Cart style", "3", assignee="ann", **component("Web")),
                    issue("SHOP-20", "Orders screen", blocked_by=["SHOP-10:3"], epic="SHOP-90", priority={"name": "High"}, **component("Web")),
                    issue("SHOP-21", "Urgent endpoint", priority={"name": "Highest"}, **component("API")), issue("SHOP-22", "Small screen", priority={"name": "Low"}, **component("Web")),
                    issue("SHOP-23", "Refund endpoint", epic="SHOP-90", priority={"name": "High"}, **component("API")), issue("SHOP-24", "Docs", priority={"name": "Highest"}))


@pytest.fixture
def store(tmp_path, jira) -> PlanningStore:
    store = seeded(tmp_path / "planning.sqlite")
    connection.save(store, "shop", base_url=BASE, username="", token="t0ken", keys=["SHOP"], actor="ada")
    store.insert("planning_jira_links", {"link_id": "pjl_1", "project_id": "shop", "kind": "filter", "ref": "77", "label": "x", "jql": "x", "url": "u", "created_by": "o", "created_at": "2027"})
    sync(store, jira)
    for row in store.rows("planning_people", "shop"):
        team.change(store, "shop", row["person_id"], {"status": "member"}, actor="olga")
    service.recommend(store, "shop", actor="olga", on=date(2026, 12, 26), evidence=no_evidence)
    return store


def sync(store, jira) -> None:
    syncing.sync(store, "shop", connection.client_for(store, "shop", send=jira))


@pytest.fixture
def lab(store) -> FakeGitLab:
    lab = FakeGitLab()
    for repository in (WEB, API):
        gitlab.link(store, "shop", source_project_id=None, url=f"https://{repository}.git", token="glpat", actor="ada", send=lab)
    lab.calls.clear()
    return lab


def merge(store, lab, path: str, iid: int) -> str | None:
    repository = next(row for row in store.rows("planning_repositories", "shop") if row["repository"].endswith(path))
    client = gitlab.client_for(store, repository, send=lab)
    return merge_http.handle(store, repository, client.merge_request(iid), client)


def who(store, name: str) -> dict:
    return next(row for row in store.rows("planning_people", "shop") if row["jira_name"] == name)


def suggested(store, name: str) -> list[str]:
    found = next_task.open_for(store, "shop", who(store, name))
    return [task["issue_key"] for task in found["options"]] if found else []


# ---- choosing --------------------------------------------------------------------------------------------------------

def test_the_front_end_and_back_end_example(store, lab):
    lab.add("shop/api", 7, "SHOP-10 Orders endpoint", "bob")
    lab.add("shop/web", 8, "Cart style", "ann", source_branch="feature/shop-11-style")
    assert merge(store, lab, "/api", 7) == "suggested" and merge(store, lab, "/web", 8) == "suggested"
    assert suggested(store, "bob") == ["SHOP-23", "SHOP-21"], "both are about as urgent, so the epic Bob just worked on comes first"
    assert suggested(store, "ann") == ["SHOP-20", "SHOP-22"], "the screen that waited for Bob's endpoint, then the less urgent one"
    reasons = next_task.open_for(store, "shop", who(store, "ann"))["options"][0]["reasons"]
    assert "It waited for SHOP-10, which is merged but still open in Jira." in reasons and "It is in web, where you work." in reasons


def test_roadmap_priority_comes_before_closeness(store, lab, jira):
    jira.issues["SHOP-23"]["fields"]["priority"] = {"name": "Low"}
    sync(store, jira)
    service.recommend(store, "shop", actor="olga", on=date(2026, 12, 26), evidence=no_evidence)
    lab.add("shop/api", 7, "SHOP-10 Orders endpoint", "bob")
    merge(store, lab, "/api", 7)
    assert suggested(store, "bob") == ["SHOP-21", "SHOP-23"]


def test_a_move_by_the_team_counts_as_priority(store, lab):
    found = service.view(store, "shop")
    service.decide(store, "shop", found["recommendation_id"], "jira:SHOP-22", "move", actor="olga", reason="Promised", before_id=found["rows"][0]["id"])
    lab.add("shop/web", 8, "SHOP-11", "ann")
    merge(store, lab, "/web", 8)
    assert suggested(store, "ann")[0] == "SHOP-22"


def test_only_ready_free_tasks_of_the_area_qualify(store, lab, jira):
    lab.add("shop/web", 8, "SHOP-11 Style", "ann")
    merge(store, lab, "/web", 8)
    assert suggested(store, "ann") == ["SHOP-22"], "the screen still waits, and a task without a component comes only when nothing else fits"
    for key in ("SHOP-22",):
        jira.issues[key]["fields"]["assignee"] = {"name": "bob", "key": "JIRAUSER-bob", "displayName": "Bob"}
    sync(store, jira)
    lab.add("shop/web", 9, "SHOP-11 Again", "ann")
    merge(store, lab, "/web", 9)
    assert suggested(store, "ann") == ["SHOP-24"]
    assert "Jira names no component for it" in json.dumps(next_task.open_for(store, "shop", who(store, "ann")))


def test_a_task_is_held_for_one_person_for_a_day(store, lab, jira):
    lab.add("shop/api", 7, "SHOP-10", "bob")
    merge(store, lab, "/api", 7)
    team.change(store, "shop", who(store, "ann")["person_id"], {"area": "api"}, actor="olga")
    lab.add("shop/web", 8, "SHOP-11", "ann")
    merge(store, lab, "/web", 8)
    assert suggested(store, "bob")[0] == "SHOP-23" and suggested(store, "ann") == ["SHOP-21"]
    client = lambda: connection.client_for(store, "shop", send=jira)  # noqa: E731
    bob = next(row for row in store.rows("planning_next_tasks", "shop") if row["issue_key"] == "SHOP-23")
    with pytest.raises(next_task.Conflict, match="held for someone else"):
        next_task.accept(store, "shop", bob["next_id"], bob["person_id"], "SHOP-21", client, actor="bob")
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    ann = next(row for row in store.rows("planning_next_tasks", "shop") if row["issue_key"] == "SHOP-21")
    assert datetime.fromisoformat(ann["held_until"]) - datetime.fromisoformat(ann["created_at"]) == timedelta(hours=24)
    store.update("planning_next_tasks", "next_id", "shop", ann["next_id"], {"held_until": past})
    next_task.accept(store, "shop", bob["next_id"], bob["person_id"], "SHOP-21", client, actor="bob")
    assert jira.issues["SHOP-21"]["fields"]["assignee"]["name"] == "bob"


# ---- merges ----------------------------------------------------------------------------------------------------------

def test_the_same_merge_gives_one_suggestion_and_a_new_one_replaces_it(store, lab):
    lab.add("shop/web", 8, "SHOP-11", "ann")
    assert [merge(store, lab, "/web", 8) for _ in range(3)] == ["suggested", None, None]
    repository = next(row for row in store.rows("planning_repositories", "shop") if row["repository"] == WEB)
    found = gitlab.describe(lab.merges[("shop/web", 8)], ["SHOP"])
    assert next_task.record_merge(store, repository, found, who(store, "ann")) is None, "two deliveries at the same moment"
    lab.add("shop/web", 9, "SHOP-11 more", "ann")
    merge(store, lab, "/web", 9)
    assert sorted(row["state"] for row in store.rows("planning_next_tasks", "shop")) == ["held", "replaced"]


@pytest.mark.parametrize("fields", [{"state": "opened"}, {"merged_at": "2020-01-01T00:00:00Z"}, {"source_branch": "develop"}, {"source_branch": "release/2.0"}, {"merged_at": None}])
def test_other_merge_requests_change_nothing(store, lab, fields):
    lab.add("shop/web", 8, "SHOP-11", "ann", **fields)
    assert merge(store, lab, "/web", 8) is None and store.rows("planning_merges", "shop") == []


def test_authors_are_matched_and_never_guessed(store, lab):
    lab.add("shop/web", 1, "SHOP-11", "a.lee", emails=["ann@example.com", "ci@example.com"])
    lab.add("shop/web", 2, "SHOP-11", "pair", emails=["ann@example.com", "bob@example.com"])
    lab.add("shop/web", 3, "SHOP-11", "renovate")
    assert [merge(store, lab, "/web", number) for number in (1, 2, 3)] == ["suggested", "no_person", "no_person"]
    pair, bot = (next(row for row in store.rows("planning_merges", "shop") if row["iid"] == number) for number in (2, 3))
    assert "@example.com" not in json.dumps(store.rows("planning_merges", "shop"))
    next_task.set_author(store, "shop", pair["merge_id"], who(store, "bob")["person_id"], actor="olga")
    next_task.set_author(store, "shop", bot["merge_id"], None, actor="olga")
    lab.add("shop/web", 4, "SHOP-11", "pair", emails=["ann@example.com"])
    lab.add("shop/web", 5, "SHOP-11", "renovate")
    assert merge(store, lab, "/web", 4) in ("suggested", "no_task") and merge(store, lab, "/web", 5) == "dismissed"
    assert next(row for row in store.rows("planning_merges", "shop") if row["iid"] == 4)["person_id"] == who(store, "bob")["person_id"]


def test_nothing_fits_or_the_author_is_away(store, lab):
    team.change(store, "shop", who(store, "ann")["person_id"], {"availability": 0}, actor="olga")
    lab.add("shop/web", 8, "SHOP-11", "ann")
    assert merge(store, lab, "/web", 8) == "no_task" and suggested(store, "ann") == []


def test_a_poll_finds_what_no_event_reported_and_says_why_it_failed(store, lab, monkeypatch):
    monkeypatch.setattr(merge_http, "_send", lambda: lab)
    lab.add("shop/web", 8, "SHOP-11", "ann")
    repository = next(row for row in store.rows("planning_repositories", "shop") if row["repository"] == WEB)
    merge_http.poll(store, repository)
    assert suggested(store, "ann") and merge_http.repositories_view(store, "shop")[1]["last_checked_at"]
    lab.status = 401
    merge_http.poll(store, repository)
    row = next(row for row in merge_http.repositories_view(store, "shop") if row["repository"] == WEB)
    assert "refused the token" in row["last_error"] and row["last_checked_at"] and suggested(store, "ann"), "the last check and the suggestion stay"


def test_linking_reads_once_and_keeps_the_token_secret(tmp_path, monkeypatch):
    store, lab = seeded(tmp_path / "p.sqlite"), FakeGitLab()
    link = lambda **more: gitlab.link(store, "shop", **{"source_project_id": None, "url": f"https://{WEB}.git", "token": "glpat", "actor": "ada", "send": lab} | more)  # noqa: E731
    with pytest.raises(RemoteError, match="refused the token"):
        link(token="wrong")
    for wrong, message in (({"url": "https://github.com/a/b"}, "GitHub is not supported"), ({"token": ""}, "Enter a GitLab token"), ({"url": "http://gitlab.example.com/a/b"}, "https"),
                           ({"source_project_id": "none"}, "no Git source")):
        monkeypatch.setattr(gitlab, "_git_source", lambda _project: None)
        with pytest.raises(ValueError, match=message):
            link(**wrong)
    assert store.rows("planning_repositories", "shop") == []
    link()
    with pytest.raises(ValueError, match="linked already"):
        link()
    assert "glpat" not in json.dumps(store.rows("planning_repositories", "shop")) and "token" not in json.dumps(merge_http.repositories_view(store, "shop"))


def test_a_linked_project_lends_its_token_only_for_its_own_repository(tmp_path, monkeypatch):
    from telemetry import connector_tokens

    store, lab = seeded(tmp_path / "p.sqlite"), FakeGitLab()
    source = {"project_id": "web", "repository": WEB, "remote_url": f"https://{WEB}.git", "credential_id": "c", "updated_at": "2027"}
    monkeypatch.setattr(gitlab, "_git_source", lambda _project: source)
    monkeypatch.setattr("telemetry.registry.default_registry", lambda: None)
    tokens = {"c": "glpat"}
    monkeypatch.setattr(connector_tokens.ConnectorTokens, "read", lambda _self, credential: tokens.get(credential))
    row = gitlab.link(store, "shop", source_project_id="web", url="", token="", actor="ada", send=lab)
    assert row["token_enc"] is None
    source["remote_url"] = "https://evil.example.com/shop/web.git"
    with pytest.raises(RemoteError, match="no longer uses this repository"):
        gitlab.client_for(store, row, send=lab)
    source["remote_url"] = f"https://{WEB}.git"
    tokens.clear()
    with pytest.raises(RemoteError, match="kept on someone's computer"):
        gitlab.client_for(store, row, send=lab)


# ---- endpoints -------------------------------------------------------------------------------------------------------

class _Inline:
    def __init__(self, target, name=None, daemon=None, args=()):
        self.start = lambda: target(*args)


@pytest.fixture
def web(store, jira, lab, monkeypatch):
    for module in (http, team_http, merge_http):
        monkeypatch.setattr(module, "_store", lambda: store)
    monkeypatch.setattr(merge_http, "_client", lambda s, p: connection.client_for(s, p, send=jira))
    monkeypatch.setattr(merge_http, "_send", lambda: lab)
    monkeypatch.setattr(merge_http.threading, "Thread", _Inline)
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    app = FastAPI()
    for router in (http.router, team_http.router, merge_http.router, merge_http.event_router, merge_http.editor_router):
        app.include_router(router)
    client = TestClient(app)
    client.headers.update({"x-internal-secret": SECRET, "x-user-id": "olga"})
    return client


ANN = {"x-user-id": "sub-ann", "x-user-verified-email": "ann@example.com"}
BOB = {"x-user-id": "sub-bob", "x-user-verified-email": "bob@example.com"}


def event(web, iid: int, repository: str = WEB) -> dict:
    return web.post("/planning/merges/events", json={"repository": repository, "iid": iid}).json()


def test_an_event_is_only_a_hint(web, store, lab):
    lab.add("shop/web", 8, "SHOP-11", "ann", state="opened")
    assert event(web, 8) == {"accepted": True, "plans": 1} and store.rows("planning_merges", "shop") == [], "GitLab says it is not merged"
    assert event(web, 99)["plans"] == 1 and event(web, 8, "gitlab.example.com/other/repo")["plans"] == 0
    lab.merges[("shop/web", 8)]["state"] = "merged"
    event(web, 8), event(web, 8)
    assert len(store.rows("planning_next_tasks", "shop")) == 1


def test_accepting_is_for_the_person_it_was_suggested_to(web, store, lab, jira):
    lab.add("shop/web", 8, "SHOP-11", "ann")
    event(web, 8)
    mine = web.get(f"{SCREEN}/me", headers=ANN).json()["next"]
    address = f"{SCREEN}/me/tasks/{mine['next_id']}"
    assert mine["options"][0]["issue_key"] == "SHOP-22" and web.get(f"{SCREEN}/me", headers=BOB).json()["next"] is None
    for headers in (BOB, {"x-user-id": "nobody"}):
        assert web.post(f"{address}/accept", json={"issue_key": "SHOP-22"}, headers=headers).status_code == 404
        assert web.post(f"{address}/skip", json={}, headers=headers).status_code == 404
    assert web.post(f"{address}/accept", json={"issue_key": "SHOP-21"}, headers=ANN).status_code == 400
    assert not [call for call in jira.calls if call[0] == "PUT"]
    assert web.post(f"{address}/accept", json={"issue_key": "SHOP-22"}, headers=ANN).json() == {"note": "Assigned to Ann."}
    assert jira.issues["SHOP-22"]["fields"]["assignee"]["name"] == "ann"
    log = store.rows("planning_assignments", "shop")[0]
    assert (log["via"], log["actor"]) == ("next_task", "sub-ann")
    assert web.post(f"{address}/accept", json={"issue_key": "SHOP-22"}, headers=ANN).status_code == 409


def test_someone_took_the_task_first(web, store, lab, jira):
    lab.add("shop/web", 8, "SHOP-11", "ann")
    event(web, 8)
    jira.issues["SHOP-22"]["fields"]["assignee"] = {"name": "bob", "displayName": "Bob"}
    mine = web.get(f"{SCREEN}/me", headers=ANN).json()["next"]
    answer = web.post(f"{SCREEN}/me/tasks/{mine['next_id']}/accept", json={"issue_key": "SHOP-22"}, headers=ANN)
    assert answer.status_code == 409 and "assigned it to Bob" in answer.json()["detail"]


def test_a_skipped_task_is_not_suggested_again(web, store, lab):
    lab.add("shop/web", 8, "SHOP-11", "ann")
    event(web, 8)
    mine = web.get(f"{SCREEN}/me", headers=ANN).json()["next"]
    assert web.post(f"{SCREEN}/me/tasks/{mine['next_id']}/skip", json={"reason": "I am on leave next week"}, headers=ANN).status_code == 204
    assert web.get(f"{SCREEN}/me", headers=ANN).json()["next"] is None
    assert "on leave" not in web.get(f"{SCREEN}/next-tasks").text, "the reason is not shown as a measure of the person"
    lab.add("shop/web", 9, "SHOP-11", "ann")
    event(web, 9)
    assert web.get(f"{SCREEN}/me", headers=ANN).json()["next"]["options"][0]["issue_key"] != "SHOP-22"


def test_operators_see_change_and_withdraw(web, store, lab):
    lab.add("shop/api", 7, "SHOP-10", "bob")
    lab.add("shop/web", 3, "SHOP-11", "stranger")
    event(web, 7, API), event(web, 3)
    found = web.get(f"{SCREEN}/next-tasks").json()
    assert found["open"][0]["person"] == "Bob" and found["unmatched"][0]["author_username"] == "stranger"
    address = f"{SCREEN}/next-tasks/{found['open'][0]['next_id']}"
    assert web.put(address, json={"issue_key": "SHOP-99"}).status_code == 400
    changed = web.put(address, json={"issue_key": "SHOP-21"}).json()
    assert changed["open"][0]["options"][0]["reasons"] == ["An operator chose this task for you."]
    assert web.put(f"{SCREEN}/merges/{found['unmatched'][0]['merge_id']}/author", json={"person_id": who(store, "ann")["person_id"]}).json()["unmatched"] == []
    assert web.delete(address).status_code == 204 and [row["person"] for row in web.get(f"{SCREEN}/next-tasks").json()["open"]] == ["Ann"]


def test_the_editor_gets_the_callers_own_suggestions(web, store, lab):
    lab.add("shop/web", 8, "SHOP-11 Style", "ann")
    event(web, 8)
    assert web.get("/planning/next-tasks/mine", headers=ANN).json() == {"tasks": []}, "the account is linked once the person opened DIA"
    web.get(f"{SCREEN}/me", headers=ANN)
    tasks = web.get("/planning/next-tasks/mine", headers={"x-user-id": "sub-ann"}).json()["tasks"]
    assert [(row["project_id"], row["issue_key"], row["merge"]) for row in tasks] == [("shop", "SHOP-22", "SHOP-11 Style")]
    assert web.get("/planning/next-tasks/mine", headers={"x-user-id": "sub-bob"}).json() == {"tasks": []}
    assert web.get("/planning/next-tasks/mine", headers={"x-user-id": ""}).status_code == 422


def test_a_finished_blocker_is_named_by_the_merge_that_finished_it(store, lab, jira):
    jira.issues["SHOP-20"] = issue("SHOP-20", "Orders screen", blocked_by=["SHOP-10:6"], **component("API"))
    jira.issues["SHOP-10"]["fields"]["status"] = status("6")
    sync(store, jira)
    lab.add("shop/api", 7, "SHOP-10", "bob")
    merge(store, lab, "/api", 7)
    options = {task["issue_key"]: task for task in next_task.open_for(store, "shop", who(store, "bob"))["options"]}
    assert "Your merge finished SHOP-10, which it waited for." in options["SHOP-20"]["reasons"]
