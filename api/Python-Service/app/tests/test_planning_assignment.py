"""Velocity, who could take a task, and writing the assignee (.archcore/planning/planning.spec.md clauses 17-22, F3)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from infra.public_https import Answer
from planning import assignment, http, recommendation, service, team, team_http
from planning.candidates import prompt_inputs
from planning.jira import connection, http as jira_http, sync as syncing
from planning.jira.http import router as jira_router
from planning.store import PlanningStore
from planning.velocity import Velocities, finish_of, periods
from tests.planning_fixtures import no_evidence, seeded
from tests.planning_jira_fake import BASE, STATUSES, FakeJira, issue, status

NOW = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
CATEGORIES = {identity: {"name": name, "category": category} for identity, (name, category) in STATUSES.items()}
KEYS = {"JIRAUSER-ann": "ann", "JIRAUSER-bob": "bob"}
SECRET = "s" * 32
SCREEN = "/planning/projects/shop"


@pytest.fixture(autouse=True)
def public_jira(monkeypatch):
    monkeypatch.setenv("APP_SECRETS_KEY", "k" * 40)
    monkeypatch.setattr(connection, "checked_address", lambda *_args, **_kwargs: "203.0.113.5")


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000+0000")


def done(key: str, days: float, who: str | None = "ann", *, points: float | None = 3, state: str = "6", started: float = 2, changes=(), **fields) -> dict:
    """An issue that ``who`` finished ``days`` ago."""
    return issue(key, state=state, assignee=who, points=points, resolutiondate=ago(days),
                 changes=[(ago(days + started), "status", "1", "3"), (ago(days), "status", "3", state), *changes], **fields)


def rows_of(*issues: dict) -> list[dict]:
    return [syncing.row_of(row, {"points": "customfield_10002", "epic": "customfield_10001"}, []) for row in issues]


def figures(*issues: dict, sprints=(), who: str = "ann") -> dict:
    return Velocities(rows_of(*issues), list(sprints), CATEGORIES, KEYS, NOW).of(who)


def sprint(number: int, ended: float, length: float = 14, board: str = "12", state: str = "closed") -> dict:
    return {"board_id": board, "sprint_id": str(number), "state": state, "start_at": syncing.utc(ago(ended + length)), "end_at": syncing.utc(ago(ended))}


# ---- velocity --------------------------------------------------------------------------------------------------------

def test_the_last_six_closed_sprints_of_the_newest_board_are_used():
    kind, spans = periods([sprint(number, number * 14) for number in range(8)] + [sprint(99, 1, board="7"), sprint(50, -5, state="active")], NOW)
    assert kind == "sprint" and len(spans) == 6 and spans[-1][1] == syncing.utc(ago(0))
    for few in ([], [sprint(1, 3), sprint(2, 17)]):
        kind, spans = periods(few, NOW)
        assert kind == "two weeks" and len(spans) == 6 and spans[0][0] == syncing.utc(ago(84))


def test_velocity_is_the_middle_half_of_the_periods():
    found = figures(*(done(f"SHOP-{number}", 7 + 14 * number, points=points) for number, points in enumerate((2, 4, 6, 8, 10, 12))))
    assert found == {"unit": "points", "period": "two weeks", "periods": 6, "enough": True, "low": 4.5, "high": 9.5, "finished": 6, "cycle_days": 2.0}


def test_a_pause_counts_and_the_time_before_someone_joined_does_not():
    found = figures(done("SHOP-1", 1, points=4), done("SHOP-2", 29, points=4), done("SHOP-3", 43, points=4))
    assert (found["periods"], found["low"], found["high"]) == (3, 3.0, 4.0)


def test_too_little_history_gives_no_number():
    found = figures(done("SHOP-1", 1), done("SHOP-2", 2), done("SHOP-3", 20))
    assert found == {"unit": "points", "period": "two weeks", "periods": 2, "enough": False}


@pytest.mark.parametrize("estimated, unit", [(8, "points"), (7, "issues")])
def test_points_need_estimates_on_eighty_percent(estimated, unit):
    assert figures(*(done(f"SHOP-{number}", 7 * number + 1, points=5 if number < estimated else None) for number in range(10)))["unit"] == unit


def finished_by(row: dict) -> tuple | None:
    found = finish_of(rows_of(row)[0], CATEGORIES, KEYS)
    return (found["person"], found["at"]) if found else None


def test_the_person_who_held_the_issue_when_it_was_finished_gets_it():
    assert finished_by(done("SHOP-1", 5, "bob", changes=[(ago(4), "assignee", "JIRAUSER-ann", "JIRAUSER-bob")])) == ("ann", syncing.utc(ago(5)))
    assert finished_by(done("SHOP-1", 5, "bob", changes=[(ago(6), "assignee", "JIRAUSER-ann", "JIRAUSER-bob")])) == ("bob", syncing.utc(ago(5)))
    assert finished_by(done("SHOP-1", 5, "bob", changes=[(ago(4), "assignee", "JIRAUSER-gone", "JIRAUSER-bob")]))[0] is None


def test_reopened_rejected_and_epic_issues():
    reopened = [(ago(4), "status", "6", "3")]
    assert finished_by(issue("SHOP-1", state="3", assignee="ann", changes=[(ago(5), "status", "3", "6"), *reopened])) is None, "open again"
    assert finished_by(done("SHOP-1", 5, changes=[*reopened, (ago(3), "status", "3", "6")])) == ("ann", syncing.utc(ago(3))), "counts once, at the last finish"
    assert finished_by(done("SHOP-1", 5, state="7")) is None and finished_by(done("SHOP-1", 5, issuetype={"name": "Epic"})) is None


# ---- team ------------------------------------------------------------------------------------------------------------

@pytest.fixture
def jira() -> FakeJira:
    history = [done(f"SHOP-{10 + number}", 7 + 14 * number, "ann", epic="SHOP-1", components=[{"name": "Web"}]) for number in range(6)]
    history += [done(f"SHOP-{20 + number}", 7 + 14 * number, "bob", components=[{"name": "API"}]) for number in range(6)]
    return FakeJira(*history, issue("SHOP-30", "New screen", points=3, epic="SHOP-1", components=[{"name": "Web"}], priority={"name": "Highest"}),
                    issue("SHOP-31", "New endpoint", points=3, components=[{"name": "API"}], priority={"name": "High"}),
                    issue("SHOP-32", "Second screen", points=3, components=[{"name": "Web"}], priority={"name": "Medium"}),
                    issue("SHOP-33", "Waits", blocked_by=["SHOP-31"]), issue("SHOP-34", "Taken", assignee="bob", points=1))


@pytest.fixture
def store(tmp_path, jira) -> PlanningStore:
    store = seeded(tmp_path / "planning.sqlite")
    connection.save(store, "shop", base_url=BASE, username="", token="t0ken", keys=["SHOP"], actor="ada")
    store.insert("planning_jira_links", {"link_id": "pjl_1", "project_id": "shop", "kind": "filter", "ref": "77", "label": "x", "jql": "x", "url": "u", "created_by": "o", "created_at": "2027"})
    syncing.sync(store, "shop", connection.client_for(store, "shop", send=jira))
    for row in store.rows("planning_people", "shop"):
        team.change(store, "shop", row["person_id"], {"status": "member"}, actor="olga")
    store.set_velocity_enabled("shop", True, actor="ada")
    service.recommend(store, "shop", actor="olga", on=date(2026, 12, 26), evidence=no_evidence)
    return store


def ids(store) -> dict[str, str]:
    return {row["jira_name"]: row["person_id"] for row in store.rows("planning_people", "shop")}


def suggested(store, commits=None) -> dict[str, dict]:
    return {row["issue_key"]: row for row in assignment.suggest(store, "shop", commits=lambda _project: commits, now=NOW)["rows"]}


def test_jira_supplies_people_and_an_operator_decides(store, jira):
    person = next(row for row in store.rows("planning_people", "shop") if row["jira_name"] == "ann")
    assert (person["display"], person["email"], person["jira_key"]) == ("Ann", "ann@example.com", "JIRAUSER-ann")
    team.change(store, "shop", person["person_id"], {"status": "left_out", "area": "Web"}, actor="olga")
    for row in jira.issues.values():
        if (row["fields"]["assignee"] or {}).get("name") == "ann":
            row["fields"]["assignee"]["displayName"] = "Ann B."
    syncing.sync(store, "shop", connection.client_for(store, "shop", send=jira))
    row = next(row for row in store.rows("planning_people", "shop") if row["jira_name"] == "ann")
    assert (row["display"], row["status"], row["area"]) == ("Ann B.", "left_out", "Web")
    assert [row["display"] for row in team.members(store, "shop")] == ["Bob"]


def test_an_account_is_linked_by_an_operator_or_a_verified_address(store):
    who = ids(store)
    assert team.person_of(store, "shop", "sub-1", None) is None
    assert team.person_of(store, "shop", "sub-1", "Ann@Example.com")["jira_name"] == "ann"
    assert team.person_of(store, "shop", "sub-1", None)["jira_name"] == "ann", "the link is kept for the editor plugins"
    assert team.person_of(store, "shop", "sub-2", "ann@example.com") is None, "a second account doesn't get the person"
    team.change(store, "shop", who["ann"], {"link": "remove"}, actor="olga")
    team.claim(store, "shop", who["ann"], subject="eve", label="Eve")
    assert team.person_of(store, "shop", "eve", None) is None, "a claim alone opens nothing"
    team.change(store, "shop", who["ann"], {"link": "confirm"}, actor="olga")
    assert team.person_of(store, "shop", "eve", None)["jira_name"] == "ann"
    assert team.person_of(store, "shop", "sub-1", "ann@example.com") is None, "the operator's link wins over the address"
    with pytest.raises(KeyError):
        team.claim(store, "shop", who["ann"], subject="mallory", label="M")
    team.claim(store, "shop", who["bob"], subject="eve", label="Eve")
    with pytest.raises(ValueError, match="linked to someone else"):
        team.change(store, "shop", who["bob"], {"link": "confirm"}, actor="olga")
    store.update("planning_people", "person_id", "shop", who["bob"], {"email": "ann@example.com"})
    team.change(store, "shop", who["ann"], {"link": "remove"}, actor="olga")
    assert team.person_of(store, "shop", "sub-1", "ann@example.com") is None, "two people share the address"


def test_names_of_the_team_stay_out_of_the_prompt(store, jira):
    jira.issues["SHOP-30"]["fields"]["summary"] = "New screen for Ann and bob"
    syncing.sync(store, "shop", connection.client_for(store, "shop", send=jira))
    from planning.candidates import build
    prompt, _known = recommendation.build_prompt(build(store, "shop", today=date(2026, 12, 26), evidence=no_evidence), prompt_inputs(store, "shop"))
    assert "New screen for [person] and [person]" in prompt and "points a sprint" not in prompt and "@example.com" not in prompt


# ---- suggestions -----------------------------------------------------------------------------------------------------

def test_each_task_goes_to_someone_who_knows_the_area_and_has_room(store):
    who, rows = ids(store), suggested(store)
    assert list(rows) == ["SHOP-30", "SHOP-31", "SHOP-32"], "in the order of the list; a blocked and an assigned issue are left out"
    assert rows["SHOP-30"]["person_id"] == who["ann"] and rows["SHOP-31"]["person_id"] is None, "Bob usually finishes 3 points and has 1 open"
    assert rows["SHOP-32"]["person_id"] is None and rows["SHOP-32"]["note"] == "Nobody in this area has room for it."
    best = rows["SHOP-30"]["options"][0]
    assert best["reasons"] == ["Usually finishes 3 points in two weeks; has 0 open issues (0 points).", "Past work: 6 in the same epic."]
    assert "Usually works in api, not in web." in rows["SHOP-30"]["options"][1]["reasons"]
    assert rows == suggested(store), "the same inputs give the same suggestions"


def test_without_the_switch_no_figure_is_computed(store):
    store.set_velocity_enabled("shop", False, actor="ada")
    rows = suggested(store)
    assert [row["person_id"] is not None for row in rows.values()] == [True, True, True]
    assert "Usually finishes" not in json.dumps(rows) and rows["SHOP-31"]["options"][0]["reasons"][0] == "Has 1 open issue."


def test_availability_an_entered_area_and_commits_count(store):
    who = ids(store)
    team.change(store, "shop", who["ann"], {"availability": 0}, actor="olga")
    assert suggested(store)["SHOP-30"]["person_id"] is None
    team.change(store, "shop", who["bob"], {"area": "web, api"}, actor="olga")
    store.set_velocity_enabled("shop", False, actor="ada")
    rows = suggested(store, commits=[{"email": "bob@example.com", "keys": {"SHOP-10"}}, {"email": "x@example.com", "keys": {"SHOP-11"}}])
    assert rows["SHOP-30"]["person_id"] == who["bob"] and "Past work: commits on 1 related issue of others." in rows["SHOP-30"]["options"][0]["reasons"]


def test_it_says_what_is_missing(tmp_path):
    store = seeded(tmp_path / "p.sqlite")
    assert assignment.suggest(store, "shop", commits=lambda _project: None)["missing"] == "Make a recommendation first."


# ---- writing to Jira -------------------------------------------------------------------------------------------------

def write(store, jira, *rows: tuple[str, str]) -> list[tuple[str, str]]:
    found = assignment.assign(store, "shop", connection.client_for(store, "shop", send=jira), [{"issue_key": key, "person_id": who} for key, who in rows], actor="olga")
    return [(row["state"], row["note"]) for row in found]


def writes(jira) -> list[tuple[str, dict]]:
    return [(path, body) for method, path, body in jira.calls if method == "PUT"]


def test_each_row_is_read_again_and_gets_its_own_result(store, jira):
    who = ids(store)
    jira.issues["SHOP-31"]["fields"]["assignee"] = {"name": "cid", "displayName": "Cid"}
    jira.issues["SHOP-32"]["fields"]["status"] = status("6")
    jira.issues["SHOP-33"]["fields"]["security"] = {"name": "Board only"}
    jira.refuse = {"SHOP-10/assignee": Answer(400, {}, {"errors": {"assignee": "User 'ann' cannot be assigned issues."}})}
    jira.issues["SHOP-10"]["fields"] |= {"assignee": None, "status": status("1")}
    found = write(store, jira, ("SHOP-31", who["ann"]), ("SHOP-32", who["ann"]), ("SHOP-33", who["ann"]), ("SHOP-10", who["ann"]), ("SHOP-99", who["ann"]), ("SHOP-30", "ppl_gone"), ("SHOP-30", who["ann"]))
    assert [state for state, _note in found] == ["skipped", "skipped", "skipped", "failed", "failed", "failed", "assigned"]
    assert found[0][1] == "Someone assigned it to Cid in the meantime." and "cannot be assigned" in found[3][1] and "can't see it" in found[4][1]
    assert writes(jira) == [("/rest/api/2/issue/SHOP-10/assignee", {"name": "ann"}), ("/rest/api/2/issue/SHOP-30/assignee", {"name": "ann"})]
    log = {row["issue_key"]: row for row in store.rows("planning_assignments", "shop")}
    assert log["SHOP-30"]["actor"] == "olga" and log["SHOP-30"]["state"] == "assigned"
    assert "SHOP-30" not in suggested(store), "the stored row knows it at once"


def test_a_refused_token_stops_the_rest(store, jira):
    who, jira.token = ids(store), "Bearer changed"
    before = len(jira.calls)
    found = write(store, jira, ("SHOP-30", who["ann"]), ("SHOP-31", who["bob"]))
    assert [state for state, _note in found] == ["failed", "failed"] and len(jira.calls) == before + 1


# ---- endpoints -------------------------------------------------------------------------------------------------------

@pytest.fixture
def web(store, jira, monkeypatch):
    for module in (http, team_http):
        monkeypatch.setattr(module, "_store", lambda: store)
    monkeypatch.setattr(team_http, "_client", lambda s, p: connection.client_for(s, p, send=jira))
    monkeypatch.setattr(team_http, "_commits", lambda _project: None)
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    app = FastAPI()
    for router in (http.router, jira_router, team_http.router):
        app.include_router(router)
    client = TestClient(app)
    client.headers.update({"x-internal-secret": SECRET, "x-user-id": "olga"})
    assert jira_http.router
    return client


def test_my_velocity_answers_for_the_caller_only(web, store):
    who = ids(store)
    unknown = web.get(f"{SCREEN}/me", params={"person_id": who["ann"]}).json()
    assert unknown["person"] is None and unknown["velocity"] is None and {row["display"] for row in unknown["people"]} == {"Ann", "Bob"}
    mine = web.get(f"{SCREEN}/me", headers={"x-user-id": "sub-1", "x-user-verified-email": "ann@example.com"}).json()
    assert mine["person"]["display"] == "Ann" and mine["velocity"]["unit"] == "points"
    assert web.post(f"{SCREEN}/me/claim", json={"person_id": who["bob"]}, headers={"x-user-id": "sub-2", "x-user-label": "Bob%20B."}).status_code == 204
    claimed = web.get(f"{SCREEN}/me", headers={"x-user-id": "sub-2"}).json()
    assert claimed["claimed"] == who["bob"] and claimed["velocity"] is None
    listed = web.get(f"{SCREEN}/team")
    assert next(row for row in listed.json()["team"] if row["display"] == "Bob")["claim_label"] == "Bob B." and "@example.com" not in listed.text
    assert web.patch(f"{SCREEN}/team/{who['bob']}", json={"link": "confirm"}).status_code == 200
    assert web.get(f"{SCREEN}/me", headers={"x-user-id": "sub-2"}).json()["person"]["display"] == "Bob"
    web.put(f"{SCREEN}/settings", json={"velocity_enabled": False})
    assert web.get(f"{SCREEN}/me", headers={"x-user-id": "sub-2"}).json()["velocity"] is None


def test_only_suggestions_carry_figures(web):
    for path in ("", "/team", "/decisions"):
        answer = web.get(f"{SCREEN}{path}")
        assert answer.status_code == 200 and "Usually finishes" not in answer.text and '"low"' not in answer.text, path
    assert web.get(SCREEN).json()["velocity_enabled"] is True and web.get(SCREEN).json()["model"]["consent"] is False


def test_assigning_over_http(web, store, jira):
    who = ids(store)
    assert web.get(f"{SCREEN}/assignments").json()["rows"][0]["issue_key"] == "SHOP-30"
    body = {"rows": [{"issue_key": "SHOP-30", "person_id": who["ann"]}]}
    assert web.post(f"{SCREEN}/assignments", json=body).json()["results"][0]["state"] == "assigned"
    assert web.get(f"{SCREEN}/assignments").json()["log"][0]["actor"] == "olga"
    for wrong in ({"rows": []}, {"rows": body["rows"] * 2}, {"rows": [{"issue_key": "../x", "person_id": "p"}]}):
        assert web.post(f"{SCREEN}/assignments", json=wrong).status_code in (400, 422)


def test_a_store_of_the_earlier_version_gets_the_new_column(tmp_path):
    import sqlite3
    path = tmp_path / "planning.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE planning_settings (project_id TEXT PRIMARY KEY, model_consent INTEGER NOT NULL DEFAULT 0, updated_by TEXT, updated_at TEXT)")
        db.execute("INSERT INTO planning_settings VALUES('shop', 1, 'ada', '2027')")
    store = PlanningStore(path)
    assert store.model_consent("shop") and not store.velocity_enabled("shop")
