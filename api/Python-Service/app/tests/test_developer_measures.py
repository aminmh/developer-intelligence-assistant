"""Developer measures (.archcore/planning/developer-measures.spec.md)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from developer_measures import collect, http, outcomes, report, rework, reviews
from developer_measures.store import MeasuresStore, oldest
from infra.git_history import pack_history
from planning import gitlab, team
from planning.jira import connection, sync as syncing
from planning.store import PlanningStore
from tests.planning_fixtures import seeded
from tests.planning_jira_fake import BASE, FakeJira, issue
from tests.test_planning_next_task import FakeGitLab

SECRET, SCREEN = "s" * 32, "/developer-measures/projects/shop"
NOW = datetime.now(timezone.utc).replace(microsecond=0)
STATUSES = {"1": {"name": "To Do", "category": "new"}, "3": {"name": "In Progress", "category": "indeterminate"}, "4": {"name": "In Review", "category": "indeterminate"},
            "6": {"name": "Done", "category": "done"}, "7": {"name": "Rejected", "category": "done"}}
SETTINGS = {"enabled": True, "review": ["4"], "rejected": ["7"], "bug_types": ["Bug"]}


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


# ---- how a task turned out -------------------------------------------------------------------------------------------

def result(status: str, *changes, assignee: str | None = "ann", since: str = ago(90), **fields) -> dict | None:
    row = {"issue_key": "SHOP-1", "title": "Cart", "type": "Story", "status_id": status, "assignee": assignee, "points": 3, "resolved_at": None, "history_json": json.dumps(list(changes))} | fields
    return next(iter(outcomes.outcomes([row], STATUSES, SETTINGS, {"A": "ann", "B": "bob"}, since)), None)


def test_a_task_succeeded_or_failed_once():
    assert result("6", (ago(5), "status", "1", "3"), (ago(2), "status", "3", "6"))["result"] == "succeeded"
    back = result("6", (ago(9), "status", "4", "3"), (ago(7), "status", "4", "3"), (ago(2), "status", "3", "6"))
    assert (back["result"], back["reason"], back["at"], back["finished_later"]) == ("failed", "sent back", ago(9), True)
    again = result("3", (ago(9), "status", "3", "6"), (ago(2), "status", "6", "3"))
    assert (again["result"], again["reason"], again["finished"], again["finished_later"]) == ("failed", "reopened", None, False)
    dropped = result("7", (ago(2), "status", "3", "7"))
    assert (dropped["result"], dropped["reason"]) == ("failed", "rejected"), "Jira calls this status done, the admin says it is not"
    assert result("6", (ago(3), "status", "4", "6"))["result"] == "succeeded", "from review to done is not sent back"
    assert result("3", (ago(3), "status", "1", "3")) is None, "still open"
    assert result("6", (ago(200), "status", "3", "6")) is None, "before the period"
    assert result("6", (ago(2), "status", "3", "6"), type="Epic") is None
    assert result("6", resolved_at=ago(4))["at"] == ago(4), "it has no history"


def test_the_result_goes_to_the_assignee_at_that_moment():
    changes = [(ago(9), "status", "4", "3"), (ago(8), "assignee", "A", "B"), (ago(2), "status", "3", "6"), (ago(1), "assignee", "B", "A")]
    found = result("6", *changes, assignee="ann")
    assert (found["person"], found["finished"]["person"]) == ("ann", "bob")
    assert result("6", (ago(9), "assignee", None, "B"), (ago(5), "status", "3", "6"), (ago(4), "assignee", "B", None), assignee=None)["person"] == "bob"
    assert result("7", (ago(5), "status", "1", "7"), assignee=None)["person"] is None, "nobody had it"


# ---- whose lines a commit changed ------------------------------------------------------------------------------------

class Repo:
    """A real repository whose commits have a chosen author and age."""

    def __init__(self, path: Path):
        self.path = path
        path.mkdir()
        self.git("init", "--quiet", "--initial-branch=history")

    def git(self, *args: str, **env: str) -> str:
        return subprocess.run(["git", *args], cwd=self.path, check=True, capture_output=True, text=True,
                              env={"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(self.path), "GIT_CONFIG_NOSYSTEM": "1", **env}).stdout.strip()

    def commit(self, who: str, days: float, message: str, files: dict[str, str | None]) -> str:
        for name, text in files.items():
            target = self.path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.unlink() if text is None else target.write_text(text)
        self.git("add", "-A")
        when = ago(days)
        self.git("commit", "--quiet", "--allow-empty", "-m", message, GIT_AUTHOR_NAME=who.title(), GIT_AUTHOR_EMAIL=f"{who}@example.com", GIT_AUTHOR_DATE=when, GIT_COMMITTER_NAME="ci",
                 GIT_COMMITTER_EMAIL="ci@example.com", GIT_COMMITTER_DATE=when)
        return self.git("rev-parse", "HEAD")

    def packed(self, _project: str = "", _revision: dict | None = None) -> bytes:
        bundle = self.path.parent / "history.bundle"
        self.git("bundle", "create", "--quiet", str(bundle), "refs/heads/history")
        return pack_history(bundle.read_bytes(), [])


def lines(*names: str) -> str:
    return "".join(f"value_{name} = {name!r}\n" for name in names)


@pytest.fixture
def repo(tmp_path) -> Repo:
    return Repo(tmp_path / "work")


def facts(repo: Repo) -> dict[str, dict]:
    _commits, found = rework.read_facts(repo.packed(), repo.git("rev-parse", "HEAD"), since=oldest(), wanted=lambda _commit: True, seen=set())
    return {row["subject"]: row for row in found}


def test_lines_are_traced_to_the_commit_that_wrote_them(repo):
    base = repo.commit("bob", 60, "base", {"app/cart.py": lines("a", "b", "c", "d")})
    first = repo.commit("ann", 20, "SHOP-1 cart", {"app/cart.py": lines("a", "b", "c", "d", "e", "f")})
    repo.commit("ann", 10, "rename", {"app/basket.py": lines("a", "b", "c", "d", "e", "x"), "app/cart.py": None})
    repo.commit("ann", 5, "one of bob's", {"app/basket.py": lines("z", "b", "c", "d", "e", "x")})
    found = facts(repo)
    assert [found[name]["added"] for name in ("base", "SHOP-1 cart", "rename")] == [4, 2, 1]
    assert found["rename"]["origins"] == {first: 1} and found["one of bob's"]["origins"] == {base: 1}
    assert found["SHOP-1 cart"]["keys"] == ["SHOP-1"] and found["base"]["origins"] == {}


def test_formatting_moves_generated_files_and_merges_do_not_count(repo):
    body = "def total(rows):\n    return sum(rows)\n\n\ndef empty():\n    return 0\n"
    repo.commit("ann", 20, "start", {"app/sum.py": body, "app/other.py": "import os\n", "dist/app.js": "var a = 1;\n", "package-lock.json": "{}\n", "README.md": "# Hi\n"})
    repo.commit("ann", 9, "format", {"app/sum.py": body.replace("    return", "\treturn").replace("\n\n\n", "\n\n")})
    repo.commit("ann", 8, "move", {"app/sum.py": body.split("\n\n\n")[0] + "\n", "app/other.py": "import os\n\n\n" + body.split("\n\n\n")[1]})
    repo.commit("ann", 7, "build", {"dist/app.js": "var b = 2;\n", "package-lock.json": '{"a": 1}\n', "README.md": "# Hello\n"})
    repo.git("checkout", "--quiet", "-b", "side", "HEAD~1")
    repo.commit("bob", 6, "side", {"app/side.py": "side = 1\n"})
    repo.git("checkout", "--quiet", "history")
    repo.git("merge", "--quiet", "--no-ff", "-m", "merge side", "side", GIT_AUTHOR_NAME="Ann", GIT_AUTHOR_EMAIL="ann@example.com", GIT_COMMITTER_NAME="ci", GIT_COMMITTER_EMAIL="c@example.com")
    found = facts(repo)
    assert "merge side" not in found
    assert {name: (found[name]["added"], found[name]["origins"]) for name in ("format", "move", "build")} == {name: (0, {}) for name in ("format", "move", "build")}


def test_a_very_large_commit_and_the_edge_of_the_history_count_for_nothing(repo, monkeypatch):
    monkeypatch.setattr(rework, "MAX_LINES", 10)
    repo.commit("ann", 20, "import", {"app/big.py": "".join(f"v{number} = {number}\n" for number in range(20))})
    repo.commit("ann", 5, "small", {"app/big.py": "".join(f"v{number} = {number + (number == 3)}\n" for number in range(20))})
    found = facts(repo)
    assert (found["import"]["bulk"], found["import"]["added"], found["small"]["added"]) == (True, 0, 1)
    head, data = repo.git("rev-parse", "HEAD"), repo.packed()
    edge = repo.git("rev-parse", "HEAD~1")
    repo.git("bundle", "create", "--quiet", str(repo.path.parent / "h.bundle"), "refs/heads/history")
    commits, cut = rework.read_facts(pack_history((repo.path.parent / "h.bundle").read_bytes(), [edge]), head, since=oldest(), wanted=lambda _commit: True, seen=set())
    assert [row["subject"] for row in commits] == ["small"] and cut[0]["origins"] == {}, "Git would credit the edge with every older line"
    assert data


def test_rework_is_the_share_of_own_lines_changed_within_30_days():
    def row(sha: str, days: float, added: int, **origins) -> dict:
        return {"repository": "shop", "sha": sha, "at": ago(days), "added": added, "origins_json": json.dumps(origins)}
    rows = [row("a", 100, 40), row("b", 40, 40), row("c", 20, 10, b=8, a=5, bobs=9), row("d", 1, 10, c=20)]
    found = rework.rework(rows)
    assert (found["added"], found["rewritten"], found["share"]) == (100, 18, 18), "8 of b, and c at most once per line; a is older than 30 days"
    assert rework.rework([])["share"] is None


# ---- comments --------------------------------------------------------------------------------------------------------

def note(who: str, **fields) -> dict:
    return {"author": {"username": who}, "body": "a private word", "system": False} | fields


def test_only_comments_of_other_people_count():
    given, threads = reviews.count([{"notes": [note("bob"), note("ann"), note("bob")]}, {"notes": [note("ann")]}, {"notes": [note("bob", system=True), note("project_7_bot_ab"), note("renovate-bot")]}, {"notes": [note("cleo")]}, {}], "Ann")
    assert (dict(given), threads) == ({"bob": 2, "cleo": 1}, 2)


# ---- the whole round and the endpoints -------------------------------------------------------------------------------

class Lab(FakeGitLab):
    def __init__(self):
        super().__init__()
        self.talk: dict[int, list[dict]] = {}

    def __call__(self, method, url, headers, _body=None):
        from infra.public_https import Answer

        for ending, answer in (("/discussions", lambda iid: self.talk.get(iid, [])), ("/diffs", lambda _iid: [{"diff": "@@ -1 +1,2 @@\n-a\n+b\n+c\n"}])):
            path = url.split("?")[0]
            if path.endswith(ending):
                self.calls.append(f"GET {path}")
                return Answer(200, {}, answer(int(path.split("/")[-2])))
        return super().__call__(method, url, headers, _body)


@pytest.fixture
def planning(tmp_path, monkeypatch) -> PlanningStore:
    monkeypatch.setenv("APP_SECRETS_KEY", "k" * 40)
    monkeypatch.setattr(connection, "checked_address", lambda *_args, **_kwargs: "203.0.113.5")
    monkeypatch.setattr(report, "_identities", lambda _projects: set())
    done = [("6", ago(20)), ("6", ago(19)), ("6", ago(18)), ("6", ago(17))]
    issues = [issue(f"SHOP-{number}", f"Task {number}", state, assignee="ann", points=2, changes=[(at.replace("+00:00", ".000+0000"), "status", "3", state)]) for number, (state, at) in enumerate(done, 1)]
    issues += [issue("SHOP-5", "Rejected", "7", assignee="ann", changes=[(ago(9).replace("+00:00", ".000+0000"), "status", "3", "7")]),
               issue("SHOP-9", "Cart is empty", "6", assignee="bob", issuetype={"name": "Bug"}, changes=[(ago(2).replace("+00:00", ".000+0000"), "status", "3", "6")])]
    store = seeded(tmp_path / "planning.sqlite")
    connection.save(store, "shop", base_url=BASE, username="", token="t0ken", keys=["SHOP"], actor="ada")
    store.insert("planning_jira_links", {"link_id": "pjl_1", "project_id": "shop", "kind": "filter", "ref": "77", "label": "x", "jql": "x", "url": "u", "created_by": "o", "created_at": "2027"})
    syncing.sync(store, "shop", connection.client_for(store, "shop", send=FakeJira(*issues)))
    for row in store.rows("planning_people", "shop"):
        team.change(store, "shop", row["person_id"], {"status": "member"}, actor="olga")
    return store


@pytest.fixture
def lab(planning) -> Lab:
    lab = Lab()
    gitlab.link(planning, "shop", source_project_id=None, url="https://gitlab.example.com/shop/web.git", token="glpat", actor="ada", send=lab)
    lab.add("shop/web", 1, "Cart", "ann", merged_at=ago(12).replace("+00:00", "Z"), updated_at=ago(12).replace("+00:00", "Z"))
    lab.talk[1] = [{"notes": [note("bob"), note("ann")]}, {"notes": [note("stranger")]}]
    return lab


@pytest.fixture
def store(tmp_path) -> MeasuresStore:
    store = MeasuresStore(tmp_path / "measures.sqlite")
    store.save_settings("shop", SETTINGS, actor="ada")
    return store


@pytest.fixture
def read(store, planning, lab, repo, monkeypatch):
    """One round over a small history in which Ann's cart commit later caused Bob's bug."""
    from telemetry import registry

    repo.commit("ann", 15, "SHOP-1 cart", {"app/cart.py": lines("a", "b", "c", "d")})
    repo.commit("ann", 10, "SHOP-2 cart again", {"app/cart.py": lines("a", "b", "c", "x")})
    repo.commit("bob", 3, "SHOP-9 fix the empty cart", {"app/cart.py": lines("a", "q", "c", "x")})
    repo.commit("eve", 2, "typo", {"app/note.py": "note = 1\n"})
    monkeypatch.setattr(registry, "default_registry", lambda: type("Registry", (), {"latest_ready": lambda _self, _project, _kinds: {"commit_sha": repo.git("rev-parse", "HEAD")}})())

    def go() -> None:
        collect.collect(store, planning, "shop", send=lab, history=repo.packed)
    go()
    return go


@pytest.fixture
def client(store, planning, lab, monkeypatch) -> TestClient:
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    monkeypatch.setattr(http, "MeasuresStore", lambda: store)
    monkeypatch.setattr(http, "PlanningStore", lambda: planning)
    monkeypatch.setattr(http, "start_round", lambda *_args, **_kwargs: True)
    app = FastAPI()
    app.include_router(http.router)
    return TestClient(app, headers={"X-Internal-Secret": SECRET, "X-User-Id": "ada", "X-Project-Role": "admin"})


def who(planning: PlanningStore, name: str) -> str:
    return next(row["person_id"] for row in planning.rows("planning_people", "shop") if row["jira_name"] == name)


def row_of(client: TestClient, name: str) -> dict:
    return next(row for row in client.get(SCREEN).json()["people"] if row["display"] == name)


def test_the_table_compares_people_without_a_score(client, read, planning):
    found = client.get(SCREEN).json()
    ann = next(row for row in found["people"] if row["display"] == "Ann")
    figures = ann["figures"]
    assert (figures["succeeded"], figures["failed"], figures["failed_by"], figures["finished"], figures["points"]) == (4, 1, {"rejected": 1}, 4, 8)
    assert (figures["commits"], figures["added"], figures["rewritten"], figures["rework_share"]) == (2, 5, 1, 20)
    assert (figures["comments"], figures["threads"], figures["merges"], figures["lines"], figures["comments_given"]) == (2, 2, 1, 3, 0)
    assert figures["bugs"] == 0, "nobody confirmed one"
    assert not any("score" in name or "rank" in name for name in figures)
    assert next(row for row in found["people"] if row["display"] == "Bob") == {"person_id": who(planning, "bob"), "display": "Bob", "tasks": 1, "figures": None}, "too little data"
    assert [row["email"] for row in found["authors"]] == ["eve@example.com"] and found["without_code"] == ["gitlab.example.com/shop/web"]


def test_every_figure_opens_what_is_behind_it_and_an_item_can_be_left_out(client, read, planning, store):
    ann = who(planning, "ann")
    behind = client.get(f"{SCREEN}/people/{ann}").json()
    assert {row["key"]: row["result"] for row in behind["tasks"]} == {"SHOP-1": "succeeded", "SHOP-2": "succeeded", "SHOP-3": "succeeded", "SHOP-4": "succeeded", "SHOP-5": "failed"}
    assert [(row["subject"], row["added"], row["rewritten"]) for row in behind["commits"]] == [("SHOP-2 cart again", 1, 0), ("SHOP-1 cart", 4, 1)]
    assert "private word" not in json.dumps(behind) and "private word" not in str(store.rows("measure_merges", "shop"))

    again = next(row for row in behind["commits"] if row["rewritten"] == 0)
    body = {"person_id": ann, "kind": "commit", "ref": again["ref"], "reason": "The customer changed the request"}
    assert client.post(f"{SCREEN}/exclusions", json=body | {"reason": ""}).status_code == 422
    assert client.post(f"{SCREEN}/exclusions", json=body | {"ref": "shop:beef"}).status_code == 404
    assert client.post(f"{SCREEN}/exclusions", json=body).status_code == 204
    assert row_of(client, "Ann")["figures"]["rework_share"] == 0
    excluded = next(row for row in client.get(f"{SCREEN}/people/{ann}").json()["commits"] if row["ref"] == again["ref"])["excluded"]
    assert (excluded["reason"], excluded["actor"]) == ("The customer changed the request", "ada")
    assert client.delete(f"{SCREEN}/exclusions/{excluded['exclusion_id']}").status_code == 204
    assert row_of(client, "Ann")["figures"]["rework_share"] == 20


def test_a_bug_counts_only_after_an_admin_confirmed_its_source(client, read, planning):
    bug = client.get(SCREEN).json()["bugs"][0]
    assert (bug["issue_key"], bug["decision"], bug["fixes"][0]["subject"]) == ("SHOP-9", None, "SHOP-9 fix the empty cart")
    source = bug["candidates"][0]
    assert (source["subject"], source["person_id"], source["lines"]) == ("SHOP-1 cart", who(planning, "ann"), 1)
    confirm = {"decision": "confirm", "repository": source["repository"], "sha": source["sha"]}
    assert client.put(f"{SCREEN}/bugs/SHOP-9", json=confirm | {"sha": "0" * 40}).status_code == 400
    assert client.put(f"{SCREEN}/bugs/SHOP-9", json=confirm).status_code == 204
    assert row_of(client, "Ann")["figures"]["bugs"] == 1
    assert client.put(f"{SCREEN}/bugs/SHOP-9", json={"decision": "reject", "reason": "The library did it"}).status_code == 204
    assert row_of(client, "Ann")["figures"]["bugs"] == 0
    assert client.put(f"{SCREEN}/bugs/SHOP-9", json={"decision": "undo"}).status_code == 204
    assert client.get(SCREEN).json()["bugs"][0]["decision"] is None


ROUTES = [("GET", ""), ("GET", "/people/ppl_1"), ("GET", "/views"), ("PUT", "/settings"), ("DELETE", "/facts"), ("POST", "/rounds"), ("PUT", "/bugs/SHOP-9"), ("PUT", "/authors"), ("POST", "/exclusions"),
          ("DELETE", "/exclusions/exc_1")]


def test_anyone_but_an_admin_learns_nothing(client, read, store):
    assert sorted((method, route.path.removeprefix("/developer-measures/projects/{project_id}")) for route in http.router.routes for method in route.methods) == sorted(
        [("GET", "/notice")] + [(method, path.replace("ppl_1", "{person_id}").replace("SHOP-9", "{issue_key}").replace("exc_1", "{exclusion_id}")) for method, path in ROUTES])
    for role in ("operator", "viewer", ""):
        for project in ("shop", "elsewhere"):
            answers = {(answer.status_code, answer.text) for method, path in ROUTES
                       if (answer := client.request(method, f"/developer-measures/projects/{project}{path}", headers={"X-Project-Role": role}, json={} if method in ("PUT", "POST") else None))}
            assert answers == {(404, '{"detail":"Not found."}')}, (role, project)
    assert store.rows("measure_views", "shop") == []


def test_members_are_told_what_is_measured_and_every_look_is_logged(client, read, planning, store):
    told = client.get(f"{SCREEN}/notice", headers={"X-Project-Role": "viewer"}).json()
    assert told == {"on": True, "measures": list(report.NOTICE)} and not any(sign.isdigit() for text in told["measures"] for sign in text.replace("30 days", ""))
    client.get(SCREEN)
    client.get(f"{SCREEN}/people/{who(planning, 'ann')}")
    assert [(row["actor"], row["what"]) for row in client.get(f"{SCREEN}/views").json()["views"]] == [("ada", "Ann, 90 days"), ("ada", "the comparison, 90 days")]
    store.save_settings("shop", SETTINGS | {"enabled": False}, actor="ada")
    assert client.get(f"{SCREEN}/notice").json() == {"on": False, "measures": []}


def test_nothing_is_collected_or_shown_while_the_switch_is_off(client, planning, lab, tmp_path, monkeypatch):
    store = MeasuresStore(tmp_path / "off.sqlite")
    monkeypatch.setattr(http, "MeasuresStore", lambda: store)
    lab.calls.clear()
    collect.collect(store, planning, "shop", send=lab)
    assert lab.calls == [] and store.due(oldest(0)) == []
    assert "people" not in client.get(SCREEN).json() and client.get(f"{SCREEN}/people/{who(planning, 'ann')}").status_code == 409
    assert store.rows("measure_views", "shop") == []
    both = {"enabled": True, "review": ["4"], "rejected": ["4"], "bug_types": []}
    assert client.put(f"{SCREEN}/settings", json=both).status_code == 400
    assert client.put(f"{SCREEN}/settings", json=both | {"rejected": ["7"]}).json()["settings"]["enabled"] is True
    assert client.delete(f"{SCREEN}/facts").status_code == 409


def test_someone_who_leaves_the_team_and_old_facts_are_deleted(client, read, planning, store):
    team.change(planning, "shop", who(planning, "ann"), {"status": "left_out"}, actor="olga")
    client.get(SCREEN)
    assert {row["person_id"] for row in store.rows("measure_commits", "shop")} == {who(planning, "bob")}
    assert [(row["person_id"]) for row in store.rows("measure_merges", "shop")] == []
    with store.connect() as db:
        db.execute("UPDATE measure_commits SET at=?", (ago(181),))
    client.get(SCREEN)
    assert store.rows("measure_commits", "shop") == []
    store.save_settings("shop", SETTINGS | {"enabled": False}, actor="ada")
    assert client.delete(f"{SCREEN}/facts").status_code == 204 and store.rows("measure_authors", "shop") == []


def test_a_round_reads_only_what_is_new_until_the_team_changes(client, read, planning, lab, store):
    lab.calls.clear()
    read()
    assert not any("discussions" in call for call in lab.calls), "each merge request is counted once"
    assert client.put(f"{SCREEN}/authors", json={"email": "eve@example.com", "person_id": who(planning, "bob")}).status_code == 204
    read()
    assert {row["subject"] for row in store.rows("measure_commits", "shop") if row["person_id"] == who(planning, "bob")} == {"SHOP-9 fix the empty cart", "typo"}
    assert any("discussions" in call for call in lab.calls)
    assert client.get(SCREEN).json()["authors"][0]["state"] == "matched"
    lab.status = 401
    read()
    failed = next(row for row in client.get(SCREEN).json()["sources"] if row["source"].startswith("gitlab:"))
    assert "refused the token" in failed["last_error"] and store.rows("measure_merges", "shop") != [], "what was read stays"


def test_old_facts_and_people_who_left_go_also_while_the_switch_or_the_module_is_off(client, read, planning, store, monkeypatch, tmp_path):
    from data_admin import paths
    from developer_measures import module

    store.save_settings("shop", SETTINGS | {"enabled": False}, actor="ada")
    team.change(planning, "shop", who(planning, "ann"), {"status": "left_out"}, actor="olga")
    monkeypatch.setattr(collect, "MeasuresStore", lambda: store)
    monkeypatch.setattr(collect, "PlanningStore", lambda: planning)
    collect.collect_due()
    assert {row["person_id"] for row in store.rows("measure_commits", "shop")} == {who(planning, "bob")}
    with store.connect() as db:
        db.execute("UPDATE measure_commits SET at=?", (ago(181),))
    monkeypatch.setattr(paths, "sqlite_files", lambda: {"measures": store.path})
    module.keep_data()
    assert store.rows("measure_commits", "shop") == []
    monkeypatch.setattr(paths, "sqlite_files", lambda: {"measures": tmp_path / "none.sqlite"})
    module.keep_data()
    assert not (tmp_path / "none.sqlite").exists()


def test_a_round_that_is_switched_off_writes_nothing_more(client, read, planning, lab, repo, store):
    repo.commit("ann", 1, "late", {"app/late.py": "late = 1\n"})
    lab.add("shop/web", 5, "Late", "ann", merged_at=ago(1).replace("+00:00", "Z"), updated_at=ago(1).replace("+00:00", "Z"))

    def slow(*_args):
        store.save_settings("shop", SETTINGS | {"enabled": False}, actor="ada")
        return repo.packed()
    collect.collect(store, planning, "shop", send=lab, history=slow)
    assert "late" not in {row["subject"] for row in store.rows("measure_commits", "shop")} and [row["iid"] for row in store.rows("measure_merges", "shop")] == [1]
    collect._running.add("shop")
    try:
        assert client.delete(f"{SCREEN}/facts").status_code == 409, "a round could write after the deletion"
    finally:
        collect._running.clear()


def test_a_corrected_author_also_moves_commits_that_left_the_history(client, read, planning, store, repo, monkeypatch):
    monkeypatch.setattr(rework, "MAX_COMMITS", 1)  # the history DIA holds now ends after the newest commit
    with store.connect() as db:
        db.execute("INSERT INTO measure_authors VALUES('shop', 'ann@example.com', 'Ann', 1, 'unmatched', NULL, ?)", (ago(170),))
    mine = lambda: {row["subject"] for row in store.rows("measure_commits", "shop") if row["person_id"] == who(planning, "ann")}
    assert mine() == {"SHOP-1 cart", "SHOP-2 cart again"}
    assert client.put(f"{SCREEN}/authors", json={"email": "ann@example.com", "person_id": None}).status_code == 204
    read()
    assert mine() == set() and {"SHOP-1 cart", "SHOP-2 cart again"} <= {row["subject"] for row in store.rows("measure_commits", "shop")}, "they can still be the fix of a bug"
    monkeypatch.setattr(rework, "MAX_COMMITS", 500)
    repo.commit("ann", 1, "still here", {"app/late.py": "late = 1\n"})
    read()
    assert next(row for row in store.rows("measure_authors", "shop") if row["email"] == "ann@example.com")["seen_at"] == ago(1), "the choice stays while the author commits"


def test_merges_stay_while_gitlab_does_not_answer(client, read, planning, lab, store):
    assert client.put(f"{SCREEN}/authors", json={"email": "eve@example.com", "person_id": who(planning, "bob")}).status_code == 204
    lab.status = 401
    read()
    assert [row["iid"] for row in store.rows("measure_merges", "shop")] == [1]


def test_figures_reach_nothing_outside_the_module():
    """No prompt, MCP tool, export or other route can hold a figure: no other file imports the module or opens its database."""
    app = Path(http.__file__).parents[1]
    others = {path.relative_to(app).as_posix(): path.read_text(encoding="utf-8") for path in app.rglob("*.py") if path.parts[-2] not in ("developer_measures", "tests")}
    assert [name for name, text in others.items() if "developer_measures" in text or "MeasuresStore" in text] == []
    assert [name for name, text in others.items() if "measures.sqlite" in text] == ["data_admin/paths.py"]
