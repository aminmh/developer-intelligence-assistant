"""Boundary rules: @.archcore/regression/dependency-and-boundary-diff.spec.md clauses 6-10, 13, F3."""

from __future__ import annotations

import pytest

from regression.boundaries import BoundaryRuleError, evaluate, validate
from regression.store import RegressionStore

RULES = validate([
    {"rule_id": "no-repo", "from": "Controller", "to": "Repository", "kind": "forbid", "severity": "error",
     "message": "Controllers go through services."},
    {"rule_id": "billing-only", "from": "src/Billing", "to": "src/Billing*", "kind": "allow_only", "severity": "warning"},
])


def edge(source, target, source_layer="", target_layer=""):
    return {"from": source, "to": target, "from_layer": source_layer, "to_layer": target_layer, "count": 1,
            "examples": [{"source": "A::x", "target": "B::y"}]}


def test_forbid_by_layer_blocks_and_allow_only_needs_acceptance():
    found = evaluate(RULES, [edge("src/Controller", "src/Repository", "Controller", "Repository"),
                             edge("src/Billing", "src/Mail"), edge("src/Billing", "src/BillingPdf"),
                             edge("src/Controller", "src/Service", "Controller", "Service")], set())
    assert [(f["rule_id"], f["to"], f["effect"]) for f in found] == [
        ("no-repo", "src/Repository", "blocks"), ("billing-only", "src/Mail", "needs_acceptance")]
    assert found[0]["message"] == "Controllers go through services." and found[0]["version"] == 1
    assert found[1]["message"] == "src/Billing may depend only on src/Billing*."
    assert found[0]["examples"] == [{"source": "A::x", "target": "B::y"}]


def test_violation_already_in_the_base_is_advisory():
    found = evaluate(RULES, [edge("src/Controller", "src/Repository", "Controller", "Repository")],
                     {("src/Controller", "src/Repository")})
    assert [(f["effect"], f["existing"]) for f in found] == [("advisory", True)]


def test_versions_rise_only_when_a_rule_changes(tmp_path):
    store = RegressionStore(tmp_path / "r.sqlite")
    first = store.put_boundary_rules("pizza", [{"rule_id": "a", "from": "X", "to": "Y", "kind": "forbid"}], "u1")
    assert [(r["rule_id"], r["version"], r["severity"]) for r in first["rules"]] == [("a", 1, "error")]
    same = store.put_boundary_rules("pizza", [{"rule_id": "a", "from": "X", "to": "Y", "kind": "forbid"},
                                              {"rule_id": "b", "from": "P", "to": "Q", "kind": "forbid"}], "u2")
    assert [(r["rule_id"], r["version"]) for r in same["rules"]] == [("a", 1), ("b", 1)]
    changed = store.put_boundary_rules("pizza", [{"rule_id": "a", "from": "X", "to": "Z", "kind": "forbid"}], "u1")
    assert [(r["rule_id"], r["version"]) for r in changed["rules"]] == [("a", 2)]
    assert store.boundary_rules("other")["rules"] == []


@pytest.mark.parametrize("bad, message", [
    ("x", "must be a list"),
    ([{"rule_id": "A b", "from": "x", "to": "y", "kind": "forbid"}], "rule_id"),
    ([{"rule_id": "a", "from": "x;drop", "to": "y", "kind": "forbid"}], "'from'"),
    ([{"rule_id": "a", "from": "x", "to": "y[", "kind": "forbid"}], "unbalanced"),
    ([{"rule_id": "a", "from": "x", "to": "y", "kind": "deny"}], "kind"),
    ([{"rule_id": "a", "from": "x", "to": "y", "kind": "forbid", "severity": "fatal"}], "severity"),
    ([{"rule_id": "a", "from": "x", "to": "y", "kind": "forbid"}] * 2, "used twice"),
])
def test_invalid_rules_are_refused(bad, message):
    with pytest.raises(BoundaryRuleError, match=message):
        validate(bad)


def test_routes_read_and_replace_rules(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from regression import http

    store = RegressionStore(tmp_path / "r.sqlite")
    monkeypatch.setattr(http, "_store", lambda: store)
    monkeypatch.setattr(http, "_authorize", lambda request, project_id: "u1")
    app = FastAPI()
    app.include_router(http.router)
    client = TestClient(app)
    put = client.put("/projects/pizza/boundary-rules",
                     json={"rules": [{"rule_id": "a", "from": "Controller", "to": "Repository", "kind": "forbid"}]})
    assert put.status_code == 200 and put.json()["rules"][0]["version"] == 1 and put.json()["updated_by"] == "u1"
    assert client.get("/projects/pizza/boundary-rules").json()["rules"][0]["rule_id"] == "a"
    assert client.put("/projects/pizza/boundary-rules", json={"rules": [{"rule_id": "a"}]}).status_code == 422


def test_gate_and_verdict_use_boundary_findings():
    from regression.findings import POLICY_VERSION, findings_from_report
    from release.gate import evaluate as gate
    from regression.model import new_report

    report = new_report("rc_1", "pizza", "rev_a", "rev_b")
    report["static_rule_changes"] = {"state": "done", "introduced": []}
    report["module_edges"] = {"added": [], "removed": [], "counts": {}}
    report["boundary_findings"] = evaluate(RULES, [edge("src/Controller", "src/Repository", "Controller", "Repository")],
                                           set())
    [finding] = [f for f in findings_from_report(report) if f["category"] == "boundaries"]
    assert (finding["effect"], finding["confidence"], finding["severity"]) == ("blocks", "confirmed", "blocker")
    assert finding["evidence"][0]["rule_id"] == "no-repo" and finding["evidence"][0]["version"] == 1

    class Store:
        def acceptance(self, *a, **k):
            return None

        carried = acceptance

    result = gate({"check_id": "rc_1", "state": "done", "report": report}, store=Store())
    assert result["outcome"] == "block" and result["policy_version"] == POLICY_VERSION
    assert {c["name"]: c["status"] for c in result["checks"]}["boundaries"] == "failed"
