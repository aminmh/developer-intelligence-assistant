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
