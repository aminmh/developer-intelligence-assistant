"""A route-level contract inferred from code (.archcore/release/release-gate-gap-handling.spec.md, clauses 1-3, F5)."""
from __future__ import annotations

from agent.core.records import RouteRecord
from regression.inferred_contract import infer, model_from_routes, normalize_path
from regression.service import create_check
from regression.store import RegressionStore
from tests.test_regression_check import Contracts, Registry, _impact_report, _run_static


def _route(method: str, path: str, handler: str = "App\\Http\\Controller::action") -> RouteRecord:
    return RouteRecord(framework="laravel", methods=(method,), path=path, handler=handler, file="routes/api.php", line=1)


BASE = [_route("GET", "/orders/{id}"), _route("POST", "/orders"), _route("GET", "/health")]


def test_inferred_contract_normalizes_paths():
    assert normalize_path("orders/{id?}/") == "/orders/{}"
    assert normalize_path("/orders/{id<\\d+>}") == normalize_path("/orders/{order}") == "/orders/{}"
    assert normalize_path("/users/<int:id>") == normalize_path("/users/:id") == "/users/{}"
    assert normalize_path("") == normalize_path("/") == "/"
    model = model_from_routes([_route("get", "orders/{id}"), RouteRecord("laravel", ("GET", "HEAD"), "/x", None, "f", 1)])
    assert sorted(model["operations"]) == ["GET /orders/{}", "GET /x", "HEAD /x"]
    assert model["schemas"] == {}


def test_inferred_contract_diffs_routes_with_the_contract_classifier():
    """Clauses 1-2: both revisions' routes become contracts; ``classify`` judges the difference."""
    candidate = [_route("GET", "/orders/{order}"), _route("GET", "/health"), _route("GET", "/vets")]
    by_revision = {"base": BASE, "candidate": candidate}
    result = infer("base", "candidate", routes=lambda revision: by_revision[revision])
    assert result["state"] == "done" and result["inferred_by"] == "route_analysis"
    assert result["operations"] == {"base": 3, "candidate": 3}
    codes = {(item["severity"], item["code"], item["operation"]) for item in result["changes"]}
    # A renamed placeholder is the same operation; a removed route breaks clients; a new one is safe.
    assert codes == {("breaking", "operation_removed", "POST /orders"), ("safe", "operation_added", "GET /vets")}


def test_inferred_contract_gaps_are_reported_not_raised():
    """F5: no routes or unreadable revisions give ``unavailable`` with a reason, never an exception."""
    empty = infer("base", "candidate", routes=lambda _revision: [])
    assert empty["state"] == "unavailable" and "no routes" in empty["reason"].lower()

    def broken(_revision):
        raise OSError("archive gone")

    failed = infer("base", "candidate", routes=broken)
    assert failed["state"] == "unavailable" and failed["changes"] == []


def test_inferred_contract_runs_only_without_a_compared_contract(tmp_path):
    """The regression check falls back to routes only when no provider contract had two versions."""
    store, registry = RegressionStore(tmp_path / "r.sqlite"), Registry()
    routes = {"rev_a": BASE, "rev_b": BASE[1:]}

    class Revision:
        definitions: dict = {}

        def __init__(self, revision_id):
            self.revision_id = revision_id

        def archive_loader(self):
            return b""

    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    report = _run_static("pizza", check["check_id"], store=store, registry=registry,
                         impact=lambda *a: _impact_report(), contracts=Contracts(),
                         revisions=lambda _project, revision_id: Revision(revision_id),
                         routes=lambda revision: routes[revision.revision_id])["report"]
    inferred = report["inferred_contract"]
    assert inferred["state"] == "done"
    assert [(i["code"], i["operation"]) for i in inferred["changes"]] == [("operation_removed", "GET /orders/{}")]

    compared = Contracts({("src1", "rev_a"): "v1", ("src1", "rev_b"): "v1"})  # one contract, unchanged
    again = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    report = _run_static("pizza", again["check_id"], store=store, registry=registry,
                         impact=lambda *a: _impact_report(), contracts=compared,
                         revisions=lambda _project, revision_id: Revision(revision_id),
                         routes=lambda revision: routes[revision.revision_id])["report"]
    assert report["inferred_contract"]["state"] == "skipped"
