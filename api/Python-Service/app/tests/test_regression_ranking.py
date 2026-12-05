"""Route ranking for an upgrade baseline: @.archcore/regression/upgrade-baseline.spec.md clauses 2-8, F2-F3."""

from __future__ import annotations

import pytest

from agent.core import records
from agent.core.records import PackageUsageRecord
from regression.ranking import collect, rank, route_key

ROUTES = [
    {"method": "GET", "path": "/orders/{id}", "action": "App\\Http\\OrderController@show"},
    {"method": "POST", "path": "/pay", "action": "App\\Http\\PayController@charge"},
    {"method": "GET", "path": "/health", "action": "App\\Http\\HealthController"},
    {"method": "ANY", "path": "/legacy", "action": "Closure"},
]
TESTS = [records.TestRecord(framework="phpunit", file="tests/OrderTest.php", test_class="Tests\\OrderTest", methods=("t",),
                    references=("/orders/1",))]
TRAFFIC = [{"method": "get", "route": "orders/{order}", "requests": 900, "p95_ms": 120, "failures": 2},
           {"method": "GET", "route": "/health", "requests": 100, "p95_ms": 5, "failures": 0}]


def test_rank_scores_with_reasons():
    ranked = rank(ROUTES, tests=TESTS, traffic=TRAFFIC, package_routes={route_key("POST", "/pay"): {"guzzlehttp/guzzle"}})
    by_path = {r["path"]: r for r in ranked}
    pay = by_path["/pay"]
    # Clauses 3, 4, 6, 7: package reach (3) + nothing covers it (2), each with its reason.
    assert pay["score"] == 5.0 and [r["reason"] for r in pay["reasons"]] == ["reaches_package", "untested"]
    assert pay["packages"] == ["guzzlehttp/guzzle"] and pay["handler"] == "App\\Http\\PayController::charge"
    # Runtime routes match code routes regardless of case, slash and placeholder names; traffic covers.
    orders = by_path["/orders/{id}"]
    assert (orders["requests"], orders["coverage"], orders["score"]) == (900, ["test", "runtime"], 1.0)
    health = by_path["/health"]
    assert health["coverage"] == ["runtime"] and health["score"] == pytest.approx(100 / 900, abs=1e-3)
    assert health["handler"] == "App\\Http\\HealthController::__invoke"
    legacy = by_path["/legacy"]
    assert legacy["score"] == 2.0 and legacy["handler"] is None
    assert [r["path"] for r in ranked] == ["/pay", "/legacy", "/orders/{id}", "/health"]


def test_rank_preselects_the_top_routes_and_lists_every_route():
    routes = [{"method": "GET", "path": f"/r{i}", "action": "C@m"} for i in range(80)]
    ranked = rank(routes, tests=None, traffic=None, package_routes=None)
    assert len(ranked) == 80  # clause 2: every route, not only changed ones
    assert sum(r["selected"] for r in ranked) == 50  # clause 8
    assert rank(routes, tests=None, traffic=None, package_routes=None, preselect=5)[4]["selected"] is True


class _Collection:
    def __init__(self, records, status="complete", gaps=()):
        self.records, self.status, self.gaps = list(records), status, list(gaps)


class _Package:
    def __init__(self, name):
        self.name = name


def _evidence(usage_status="complete"):
    from agent.core.capability import Capability

    usage = [PackageUsageRecord("guzzlehttp/guzzle", "App\\Pay\\Gateway::charge", "src/Pay/Gateway.php", 12, "new",
                                "GuzzleHttp\\Client"),
             PackageUsageRecord("monolog/monolog", "App\\Log::write", "src/Log.php", 3, "new", "Monolog\\Logger")]
    return {Capability.TEST_CONVENTIONS: _Collection(TESTS),
            Capability.INSTALLED_PACKAGES: _Collection([_Package("guzzlehttp/guzzle"), _Package("monolog/monolog")]),
            Capability.PACKAGE_USAGE: _Collection(usage, status=usage_status,
                                                  gaps=[{"reason": "PHP facts are unavailable"}] if usage_status == "unavailable" else [])}


def test_collect_uses_every_signal_and_walks_only_chosen_packages():
    walked = []

    def impact(project_id, revision_id, args):
        walked.append(args["symbols"])
        return {"routes": [{"method": "POST", "path": "pay"}]}

    result = collect("pizza", "rev_a", ["guzzlehttp/guzzle"], routes=lambda *_: ROUTES,
                     traffic=lambda *_: {"available": True, "routes": TRAFFIC}, evidence=lambda *_: _evidence(),
                     impact=impact)
    assert walked == [["App\\Pay\\Gateway::charge"]]  # monolog was not chosen
    assert result["signals"] == {"coverage": "available", "traffic": "available", "package_usage": "available"}
    assert result["routes"][0]["path"] == "/pay" and result["routes"][0]["packages"] == ["guzzlehttp/guzzle"]
    assert (result["total"], result["selected"]) == (4, 4)


def test_collect_without_telemetry_or_package_usage_ranks_on_the_rest():
    # Clause 5 and F2: missing signals are recorded; the ranking still covers every route.
    result = collect("pizza", "rev_a", ["guzzlehttp/guzzle"], routes=lambda *_: ROUTES,
                     traffic=lambda *_: {"available": False, "reason": "ClickHouse is not configured."},
                     evidence=lambda *_: _evidence("unavailable"), impact=lambda *a: pytest.fail("no walk"))
    assert result["signals"]["traffic"] == "ClickHouse is not configured."
    assert result["signals"]["package_usage"] == "PHP facts are unavailable"
    assert {r["path"] for r in result["routes"]} == {"/orders/{id}", "/pay", "/health", "/legacy"}
    assert all(r["requests"] == 0 for r in result["routes"])
    no_packages = collect("pizza", "rev_a", [], routes=lambda *_: ROUTES,
                          traffic=lambda *_: (_ for _ in ()).throw(RuntimeError("down")), evidence=lambda *_: {})
    assert no_packages["signals"] == {"coverage": "test conventions could not be read for this revision",
                                      "traffic": "Runtime telemetry could not be read.",
                                      "package_usage": "no packages chosen"}


def test_collect_refuses_a_package_that_is_not_installed():
    from regression.service import RegressionRequestError

    with pytest.raises(RegressionRequestError, match="Not installed in this revision: acme/missing"):
        collect("pizza", "rev_a", ["acme/missing"], routes=lambda *_: ROUTES, evidence=lambda *_: _evidence(),
                traffic=lambda *_: {"available": False})
