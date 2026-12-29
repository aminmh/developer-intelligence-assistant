"""Module dependency diff: @.archcore/regression/dependency-and-boundary-diff.spec.md clauses 1-5, 12, F1-F2."""

from __future__ import annotations

import pytest

from agent.core.records import CodeRoleRecord, ModuleRecord
from regression.structure_diff import diff, module_edges, module_of, structure

MODULES = [ModuleRecord("symfony", "src/Controller/", "src/Controller", "Controller"),
           ModuleRecord("symfony", "src/Repository/", "src/Repository", "Repository"),
           ModuleRecord("symfony", "src/Controller/Admin/", "src/Controller/Admin", "Controller")]
ROLES = [CodeRoleRecord("symfony", "test", "tests/")]


def edge(source_file, target_file, source="S", target="T"):
    return {"source": source, "source_file": source_file, "target": target, "target_file": target_file, "kind": "method_call"}


def test_module_of_longest_record_then_folder_fallback():
    assert module_of("src/Controller/OrderController.php", MODULES) == ("src/Controller", "Controller")
    assert module_of("src/Controller/Admin/Users.php", MODULES) == ("src/Controller/Admin", "Controller")
    assert module_of("app/src/Repository/Repo.php", MODULES, prefix="app/") == ("src/Repository", "Repository")
    assert module_of("src/Billing/Invoice/Pdf.php", MODULES) == ("src/Billing", "")  # top two folder segments
    assert module_of("bootstrap.php", MODULES) == ("(root)", "")


def test_module_edges_count_pairs_and_skip_test_code():
    pairs = module_edges([edge("src/Controller/A.php", "src/Repository/R.php", "A::x", "R::find"),
                          edge("src/Controller/B.php", "src/Repository/R.php", "B::y", "R::find"),
                          edge("src/Controller/A.php", "src/Controller/B.php"),  # same module: not a dependency
                          edge("tests/ATest.php", "src/Repository/R.php")],  # clause 12: test code creates no edge
                         MODULES, ROLES)
    assert list(pairs) == [("src/Controller", "src/Repository")]
    row = pairs[("src/Controller", "src/Repository")]
    assert (row["count"], row["from_layer"], row["to_layer"]) == (2, "Controller", "Repository")
    assert row["examples"] == [{"source": "A::x", "target": "R::find"}, {"source": "B::y", "target": "R::find"}]


def test_diff_lists_added_and_removed_module_pairs():
    base = module_edges([edge("src/Controller/A.php", "src/Billing/Pay.php")], MODULES, ROLES)
    candidate = module_edges([edge("src/Controller/A.php", "src/Repository/R.php")], MODULES, ROLES)
    result = diff(base, candidate)
    assert [(e["from"], e["to"]) for e in result["added"]] == [("src/Controller", "src/Repository")]
    assert [(e["from"], e["to"]) for e in result["removed"]] == [("src/Controller", "src/Billing")]
    assert result["counts"] == {"added": 1, "removed": 1, "unchanged": 0}


def test_structure_reads_both_graphs_and_states_a_missing_one():
    graphs = {"rev_a": [], "rev_b": [edge("src/Controller/A.php", "src/Repository/R.php")]}
    rules = [{"rule_id": "no-repo", "version": 2, "from": "Controller", "to": "Repository", "kind": "forbid",
              "severity": "error", "message": ""}]
    done = structure("pizza", {"revision_id": "rev_a"}, {"revision_id": "rev_b"}, modules=MODULES, roles=ROLES,
                     prefix="", rules=rules, edges=lambda _p, row: graphs[row["revision_id"]], references_gap=lambda _row: None)
    assert done["state"] == "done" and done["module_edges"]["counts"]["added"] == 1
    assert [f["rule_id"] for f in done["boundary_findings"]] == ["no-repo"]
    assert done["rules"] == [{"rule_id": "no-repo", "version": 2}]
    missing = structure("pizza", {"revision_id": "rev_a"}, {"revision_id": "rev_b"}, modules=MODULES, roles=ROLES,
                        prefix="", rules=[], edges=lambda _p, row: None if row["revision_id"] == "rev_a" else [],
                        references_gap=lambda _row: None)
    assert missing == {"state": "unavailable", "reason": "The base revision's dependency graph could not be read."}


@pytest.mark.parametrize("side,revision", [("candidate", "rev_b"), ("base", "rev_a")])
def test_structure_is_not_compared_while_references_are_missing(side, revision):
    """One revision with a language server's edges and one without would show dependencies that nobody changed."""
    done = structure("pizza", {"revision_id": "rev_a"}, {"revision_id": "rev_b"}, modules=MODULES, roles=ROLES, prefix="",
                     rules=[], edges=lambda *_a: pytest.fail("compared"),
                     references_gap=lambda row: "pending" if row["revision_id"] == revision else None)
    assert done["state"] == "unavailable" and f"of the {side} revision are still being found" in done["reason"]


def test_structure_in_the_saved_report_and_partial_when_unavailable(tmp_path):
    from regression.store import RegressionStore
    from tests.test_regression_check import Contracts, Registry, _impact_report, _run_static, create_check

    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()
    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    truncated = {**_impact_report(), "truncated": True}
    saved = _run_static("pizza", check["check_id"], store=store, registry=registry, impact=lambda *a: truncated,
                        contracts=Contracts(), structure=lambda *a, **k: {"state": "unavailable", "reason": "no graph"})
    report = saved["report"]
    assert report["module_edges"] is None and report["boundary_findings"] == []
    assert {"capability": "module_dependencies", "status": "unavailable", "reasons": ["no graph"],
            "affects": "new module dependencies and boundary rules are not checked"} in report["partial"]
    again = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    done = _run_static("pizza", again["check_id"], store=store, registry=registry, impact=lambda *a: truncated,
                       contracts=Contracts())["report"]
    # F2: a truncated impact walk does not truncate the module diff, and the report says so.
    assert any("module dependency diff still compares every edge" in note for note in done["notes"])


def test_providers_map_conventional_folders(tmp_path):
    from agent.core.revision import RevisionContext
    from agent.plugins.frameworks.laravel.modules import provide_modules as laravel
    from agent.plugins.frameworks.symfony.modules import provide_modules as symfony

    for name in ("src/Controller/A.php", "src/Repository/B.php", "src/Billing/C.php", "app/Models/User.php",
                 "app/Http/Controllers/X.php"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("<?php")
    context = RevisionContext.from_directory(tmp_path)
    assert [(r.module, r.layer) for r in symfony(context)] == [("src/Controller", "Controller"),
                                                               ("src/Repository", "Repository")]
    assert {(r.module, r.layer) for r in laravel(context)} == {("app/Http/Controllers", "Controller"),
                                                               ("app/Models", "Model")}


def test_rows_dependencies_section_flags_violations():
    from regression.summary import build_summary, rows

    report = {"module_edges": {"added": [{"from": "src/Controller", "to": "src/Repository", "count": 2},
                                         {"from": "src/Controller", "to": "src/Mail", "count": 1}],
                               "removed": [{"from": "src/Order", "to": "src/Legacy", "count": 4}],
                               "counts": {"added": 2, "removed": 1, "unchanged": 9}},
              "boundary_findings": [{"rule_id": "no-repo", "version": 1, "from": "src/Controller",
                                     "to": "src/Repository", "effect": "blocks", "message": "Use a service."}]}
    page = rows(report, "dependencies")
    assert [(r["to"], r["state"], r["violates"]) for r in page["rows"]] == [
        ("src/Repository", "added", ["no-repo"]), ("src/Mail", "added", []), ("src/Legacy", "removed", [])]
    assert page["counts"] == {"added": 2, "removed": 1}
    summary = build_summary(report)
    assert summary["sections"]["dependencies"] == 3
    assert [i["kind"] for i in summary["attention"]] == ["boundary_violation"]
