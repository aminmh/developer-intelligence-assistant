"""The live and the newest version, and who calls a route in each. Spec: .archcore/linked-repositories/linked-repositories.spec.md"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from api_contracts.store import ContractStore
from projects.frontend.callers import callers_of_routes
from projects.frontend.linked_code import LinkedCodeUnavailable
from projects.linked_versions import choose_live, kept_revisions, live_options, versions
from projects.stack.store import StackStore


class Registry:
    def __init__(self, revisions, running=()):
        self.revisions, self.running = revisions, list(running)

    def project_revisions(self, project_id):
        return self.revisions.get(project_id, [])

    def latest_ready(self, project_id):
        return next(iter(self.project_revisions(project_id)), None)

    def running_deployments(self, project_id):
        return [{"environment": environment, "commit_sha": sha} for project, environment, sha in self.running if project == project_id]


def revision(name, branch, kind="git", state="ready"):
    return {"revision_id": f"rev_{name}", "commit_sha": name * 8, "source_kind": kind, "state": state, "commit": {"branch": branch}}


WEB = [revision("t", "main", kind="working_tree"), revision("n", "develop"), revision("f", "main", state="failed"), revision("m", "main"), revision("o", "main")]


@pytest.fixture
def stacks(tmp_path):
    return StackStore(tmp_path / "stack.sqlite")


def shown(registry, stacks):
    found = versions("web", registry=registry, store=stacks)
    return [found[key] and found[key]["revision_id"] for key in ("live", "newest")], found["live_unknown"]


def test_live_is_what_an_operator_named_and_never_a_guess(stacks):
    registry = Registry({"web": WEB}, [("web", "local", "o" * 8)])
    ids, why = shown(registry, stacks)
    assert ids == [None, "rev_n"] and why.startswith("No live branch")                      # something runs, but nobody called it live
    choose_live("web", "main", None, user="alice", store=stacks)
    assert shown(registry, stacks) == (["rev_m", "rev_n"], None)                            # not the working tree, not the failed one
    choose_live("web", "release", None, store=stacks)
    assert shown(registry, stacks) == ([None, "rev_n"], "No commit of release is indexed.")
    choose_live("web", None, None, store=stacks)
    assert stacks.live_choice("web") is None
    for bad in ("", 7, "a\nb"):
        with pytest.raises(ValueError):
            choose_live("web", bad, None, store=stacks)


def test_live_by_monitoring(stacks):
    registry = Registry({"web": WEB}, [("web", "production", "o" * 8), ("web", "production", "o" * 8), ("web", "staging", "n" * 8)])
    choose_live("web", None, "production", store=stacks)
    options = live_options("web", registry=registry, store=stacks)
    assert (options["live"]["revision_id"], options["live"]["chosen_by"]) == ("rev_o", "running in production")
    assert (options["branches"], options["environments"]) == (["develop", "main"], ["production", "staging"])
    registry.running.append(("web", "production", "n" * 8))
    assert shown(registry, stacks)[1] == "2 different commits are running in production."
    registry.running[:] = [("web", "production", "z" * 8)]
    assert "(zzzzzzzz) is not indexed" in shown(registry, stacks)[1]
    registry.running.clear()
    assert "nothing running in production" in shown(registry, stacks)[1]
    choose_live("web", "main", "production", store=stacks)
    assert shown(registry, stacks)[0][0] == "rev_m"                                         # the branch stands in while nothing reports


def test_cleanup_keeps_the_live_revision(stacks):
    registry = Registry({"web": WEB}, [("web", "production", "o" * 8)])
    assert kept_revisions("web", registry=registry, store=stacks) == set()
    choose_live("web", "main", "production", store=stacks)
    assert kept_revisions("web", registry=registry, store=stacks) == {"rev_m", "rev_o"}


# ── callers ──────────────────────────────────────────────────────────────────

ROUTES = [{"method": method, "path": path, "handler": f"H{number}", "file": "routes.php", "line": number, "declared": "", "symbols": []}
          for number, (method, path) in enumerate([("GET", "/cart/summary"), ("GET", "/orders/{id}"), ("GET", "/orders/export"), ("POST", "/orders")])]


def ui_map(*requests, found_by="parser"):
    calls = [{"id": number, "method": method, "url": url, "file": "src/api.ts", "line": number + 1, "symbol": "f"} for number, (method, url) in enumerate(requests)]
    components = [{"id": "Cart", "name": "Cart", "file": "src/Cart.vue", "http_calls": [call["id"] for call in calls], "uses": []}]
    return {"http_calls": calls, "components": components, "routes": [{"path": "/cart", "component_id": "Cart"}], "found_by": found_by}


class Code:
    """Stands in for LinkedCode: the UI map of each revision, or why it cannot be read."""

    def __init__(self, registry, stacks, maps, routes=ROUTES):
        self.registry, self.stack_store, self.maps, self.back = registry, stacks, maps, routes

    def _read(self, value):
        if isinstance(value, str):
            raise LinkedCodeUnavailable(value)
        return value

    def routes(self, _project):
        return {"routes": self._read(self.back)}

    def ui_maps(self, _project, revision_id):
        return {"maps": [self._read(self.maps[revision_id])]}


@pytest.fixture
def contracts(tmp_path):
    store = ContractStore(tmp_path)
    store.link("web", "api")
    return store


def ask(contracts, stacks, maps, *routes, back=ROUTES):
    code = Code(Registry({"web": WEB}), stacks, maps, back)
    wanted = [dict(zip(("method", "path"), route.split(" "))) for route in routes]
    return callers_of_routes("api", wanted, store=contracts, code=code)["front_ends"][0]


def test_a_route_only_the_live_front_end_calls_breaks_users_now(contracts, stacks):
    """The example of the plan: GET /cart/total is gone from both newest repositories, and the live cart still calls it."""
    choose_live("web", "main", None, store=stacks)
    maps = {"rev_m": ui_map(("GET", "/api/cart/total")), "rev_n": ui_map(("GET", "/api/cart/summary"))}
    [caller] = ask(contracts, stacks, maps, "GET /cart/total")["callers"]
    assert (caller["when"], caller["gone_in_newest"], caller["request"]) == ("now", True, "GET /api/cart/total")
    assert (caller["components"][0]["name"], caller["screens"], caller["files"]) == ("Cart", [{"path": "/cart", "app": None}], [{"file": "src/api.ts", "line": 1}])
    [caller] = ask(contracts, stacks, maps, "GET /cart/summary")["callers"]
    assert (caller["when"], caller["gone_in_newest"]) == ("next_release", False)


def test_a_request_belongs_to_its_best_route_only(contracts, stacks):
    maps = {"rev_n": ui_map(("GET", "/orders/export"), ("GET", "/orders/{orderId}"), ("POST", "/orders"))}
    assert [caller["request"] for caller in ask(contracts, stacks, maps, "GET /orders/{id}")["callers"]] == ["GET /orders/{orderId}"]
    assert [caller["request"] for caller in ask(contracts, stacks, maps, "ANY /orders")["callers"]] == ["POST /orders"]
    assert ask(contracts, stacks, maps, "GET /orders/{order}")["callers"][0]["possible"] is False      # another parameter name is the same route


def test_an_unknown_live_version_is_said_and_never_called_live(contracts, stacks):
    found = ask(contracts, stacks, {"rev_n": ui_map(("GET", "/cart/summary"), ("GET", None))}, "GET /cart/summary")
    assert (found["live"], found["callers"][0]["when"], found["unresolved_requests"]) == (None, "live_unknown", 1)
    assert found["live_unknown"].startswith("No live branch")


def test_what_cannot_be_read_is_not_unused(contracts, stacks):
    choose_live("web", "main", None, store=stacks)
    calls = ui_map(("GET", "/cart/summary"))
    unread = ask(contracts, stacks, {"rev_m": calls, "rev_n": "No parser."}, "GET /cart/summary")
    assert (unread["checked"], unread["callers"][0]["when"], unread["callers"][0]["gone_in_newest"]) == (False, "now", False) and "No parser." in unread["reason"]
    live_unread = ask(contracts, stacks, {"rev_m": "Archive missing.", "rev_n": calls}, "GET /cart/summary")
    assert (live_unread["checked"], live_unread["callers"][0]["when"]) == (True, "live_unknown") and "Archive missing." in live_unread["live_unknown"]
    no_routes = ask(contracts, stacks, {}, "GET /cart/summary", back="No consent.")
    assert (no_routes["checked"], no_routes["callers"]) == (False, []) and "No consent." in no_routes["reason"]
    nobody = ask(contracts, stacks, {"rev_m": ui_map(), "rev_n": ui_map()}, "GET /cart/summary")
    assert (nobody["checked"], nobody["callers"]) == (True, [])


def test_contract_pairs_are_checked_too_and_bad_input_is_refused(tmp_path, stacks):
    store = ContractStore(tmp_path / "c")
    source = store.create_source("api", "upload", "Orders", {})
    store.attach(source["source_id"], "web", "consumer")
    code = Code(Registry({"web": WEB}), stacks, {"rev_n": ui_map(("POST", "/orders"))})
    assert [row["project_id"] for row in callers_of_routes("api", [{"method": "POST", "path": "/orders"}], store=store, code=code)["front_ends"]] == ["web"]
    assert callers_of_routes("web", [{"method": "GET", "path": "/x"}], store=store, code=SimpleNamespace())["front_ends"] == []
    for bad in (None, [], [{}], [{"method": "GET", "path": ""}], [{"path": "/x"}] * 51):
        with pytest.raises(ValueError):
            callers_of_routes("api", bad, store=store, code=code)


def test_code_that_was_not_read_is_no_evidence_of_an_unused_route(contracts, stacks):
    choose_live("web", "main", None, store=stacks)
    cut = "1 file(s) could not be read this time."
    live, newest = ui_map(("GET", "/cart/summary")), ui_map(("POST", "/orders"))
    found = ask(contracts, stacks, {"rev_m": live, "rev_n": {**newest, "incomplete": [cut]}}, "GET /cart/summary")
    assert found["checked"] and cut in found["incomplete"]
    assert [(caller["when"], caller["gone_in_newest"]) for caller in found["callers"]] == [("now", False)]      # it may only be unread
    found = ask(contracts, stacks, {"rev_m": {**live, "incomplete": [cut]}, "rev_n": newest}, "POST /orders")
    assert [caller["when"] for caller in found["callers"]] == ["live_unknown"] and cut in found["incomplete"]
    assert ask(contracts, stacks, {"rev_m": live, "rev_n": newest}, "GET /cart/summary")["incomplete"] is None


def test_every_asked_route_a_request_may_reach_gets_it(contracts, stacks):
    names = ["orders", "carts", "users", "items", "pays"]
    back = [{**ROUTES[0], "path": f"/api/{name}/{{id}}", "handler": name} for name in names]
    maps = {"rev_n": ui_map(("GET", "/api/{resource}/{id}"))}
    found = ask(contracts, stacks, maps, *(f"GET /api/{name}/{{id}}" for name in names), back=back)["callers"]
    assert {(caller["route"], caller["possible"]) for caller in found} == {(f"GET /api/{name}/{{id}}", True) for name in names}


def test_a_request_whose_method_is_decided_at_run_time_may_call_any_method(contracts, stacks):
    unknown = ui_map(("GET", "/orders"))
    unknown["http_calls"][0]["method_unknown"] = True
    [caller] = ask(contracts, stacks, {"rev_n": unknown}, "POST /orders")["callers"]
    assert (caller["request"], caller["possible"]) == ("ANY /orders", True)


def test_a_request_no_component_of_a_workspace_makes_is_still_a_caller(contracts, stacks):
    apart = {**ui_map(), "unreached_calls": [{"id": 7, "method": "POST", "url": "/orders", "file": "libs/api.ts", "line": 3}]}
    [caller] = ask(contracts, stacks, {"rev_n": apart}, "POST /orders")["callers"]
    assert (caller["files"], caller["components"]) == ([{"file": "libs/api.ts", "line": 3}], [])


# ── which commit is newest ───────────────────────────────────────────────────

def dated(name, branch, committed_at, created_at="2026-12-27 10:00:00.000000", **more):
    return {**revision(name, branch), "commit": {"branch": branch, "committed_at": committed_at}, "created_at": created_at, **more}


def test_an_old_commit_indexed_late_is_neither_newest_nor_live(stacks):
    rows = [dated("a", "main", "2026-12-01T09:00:00+03:30"), dated("b", "main", "2026-12-26T01:00:00+03:30"), dated("c", "main", "2026-12-25T23:00:00Z")]
    choose_live("web", "main", None, store=stacks)
    registry = Registry({"web": rows})
    assert shown(registry, stacks) == (["rev_c", "rev_c"], None)                            # 23:00Z is after 01:00+03:30
    assert kept_revisions("web", registry=registry, store=stacks) == {"rev_c"}
    rows.insert(0, dated("d", "main", None, created_at="2026-12-26 08:00:00.000000"))       # no commit time: when it was indexed
    assert shown(registry, stacks)[0] == ["rev_d", "rev_d"]


def test_a_commit_fast_forwarded_to_the_live_branch_is_live(tmp_path, stacks):
    from telemetry.registry import SnapshotRegistry
    from telemetry.snapshot import Snapshot

    registry = SnapshotRegistry(tmp_path / "registry")
    old, new = Snapshot("web", "a" * 40, "1" * 64), Snapshot("web", "b" * 40, "2" * 64)
    registry.register(old, commit={"branch": "main", "committed_at": "2026-12-01T00:00:00Z"})
    registry.register(new, commit={"branch": "develop", "committed_at": "2026-12-02T00:00:00Z", "author": "Amin"})
    for snapshot in (old, new):
        registry.transition(snapshot, "ready")
    choose_live("web", "main", None, store=stacks)
    live = lambda: versions("web", registry=registry, store=stacks)["live"]["commit_sha"]   # noqa: E731
    assert live() == "a" * 40
    for branch in ("main", "main", "develop"):                                              # main was moved to it and synced
        registry.register(new, commit={"branch": branch, "author": "Someone else"})
    row = registry.get("web", "b" * 40)
    assert (row["branches"], row["commit"]["author"], live()) == (["develop", "main"], "Amin", "b" * 40)
    assert live_options("web", registry=registry, store=stacks)["branches"] == ["develop", "main"]


def test_a_link_is_read_from_the_newest_commit_not_from_a_working_tree(tmp_path, stacks):
    from projects.frontend.linked_code import LinkedCode

    read = lambda rows: LinkedCode(registry=Registry({"web": rows}), source_resolver=object(), cache_dir=tmp_path, stack_store=stacks).revision("web")["revision_id"]   # noqa: E731
    assert read(WEB) == "rev_n"
    assert read(WEB[:1]) == "rev_t"                                                         # an uploaded project has nothing else
