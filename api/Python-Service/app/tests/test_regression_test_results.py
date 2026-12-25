"""Uploaded test results: @.archcore/regression/agent-change-verification.spec.md clauses 13-16, F4."""

from __future__ import annotations

import pytest

from regression import verification
from regression.junit import MAX_BYTES, JUnitError, parse_junit, summarize
from regression.model import new_report
from regression.store import RegressionStore

PHPUNIT = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="Unit">
    <testcase name="testTotal" class="Tests\\Unit\\OrderTest" classname="Tests.Unit.OrderTest" file="/app/tests/Unit/OrderTest.php"/>
    <testcase name="testTax" classname="Tests.Unit.OrderTest" file="/app/tests/Unit/OrderTest.php">
      <failure message="Failed asserting that 10 is identical to 1.">trace</failure>
    </testcase>
    <testcase name="testMail" classname="Tests.Unit.MailTest" file="/app/tests/Unit/MailTest.php"><error message="boom"/></testcase>
    <testcase name="testLater" classname="Tests.Unit.MailTest"><skipped/></testcase>
  </testsuite>
</testsuites>
"""


def test_junit_cases_parse_across_runners():
    cases = parse_junit(PHPUNIT)
    assert [(c["name"], c["status"]) for c in cases] == [("testTotal", "passed"), ("testTax", "failed"),
                                                         ("testMail", "failed"), ("testLater", "skipped")]
    assert cases[1]["message"].startswith("Failed asserting")
    pytest_xml = '<testsuite><testcase classname="tests.test_order" name="test_total"/></testsuite>'
    assert parse_junit(pytest_xml)[0]["class"] == "tests.test_order"


@pytest.mark.parametrize("bad, message", [
    ("<html/>", "not JUnit XML"),
    ("<testsuites>", "could not be parsed"),
    ("<testsuites></testsuites>", "no test cases"),
    ('<!DOCTYPE x [<!ENTITY a "aaaa">]><testsuites/>', "DOCTYPE or ENTITY"),
    ("x" * (MAX_BYTES + 1), "larger than"),
])
def test_junit_malformed_uploads_are_refused(bad, message):
    with pytest.raises(JUnitError, match=message):
        parse_junit(bad)


def test_junit_cases_link_to_tests_that_reach_changed_code():
    to_run = [{"fqn": "Tests\\Unit\\OrderTest::testTax", "path": "tests/Unit/OrderTest.php", "line": 20},
              {"fqn": "Tests\\Unit\\OrderTest::testTotal", "path": "tests/Unit/OrderTest.php", "line": 10},
              {"fqn": "Tests\\Feature\\CartTest::testAdd", "path": "tests/Feature/CartTest.php", "line": 5}]
    summary = summarize(parse_junit(PHPUNIT), to_run)
    assert summary["counts"] == {"passed": 1, "failed": 2, "skipped": 1}
    assert [t["status"] for t in summary["to_run"]] == ["failed", "passed", "missing"]
    assert {(f["name"], f["covers_changed_code"]) for f in summary["failing"]} == {("testTax", True), ("testMail", False)}


def _verification(tmp_path, tests):
    store = RegressionStore(tmp_path / "r.sqlite")
    check = store.create("pizza", "rev_base", "rev_wt")
    report = new_report(check["check_id"], "pizza", "rev_base", "rev_wt")
    report["static_rule_changes"] = {"state": "done", "introduced": [], "fixed": []}
    report["tests"] = tests
    report["provenance"] = {"candidate": {"revision_id": "rev_wt", "kind": "working_tree", "tree_signature": "wt_" + "e" * 64}}
    store.save("pizza", check["check_id"], state="done", report=report)
    row = store.create_verification("pizza", check["check_id"], "rev_base", "rev_wt", {}, "u1")
    return store, row["verification_id"]


class _Registry:
    def get_by_revision_id(self, project_id, revision_id):
        return {"revision_id": revision_id, "state": "ready"}


def test_tests_failing_upload_covering_changed_code_blocks(tmp_path):
    store, verification_id = _verification(tmp_path, [
        {"fqn": "Tests\\Unit\\OrderTest::testTax", "path": "tests/Unit/OrderTest.php", "line": 20}])
    before = verification.read("pizza", verification_id, store=store, registry=_Registry())
    # Clause 16: without an upload the tests are not_run, and a pass says so.
    assert before["verdict"] == "pass" and before["tests"]["state"] == "not_run"
    assert {"name": "tests", "status": "not_run", "reason": "No test results were uploaded."} in before["unverified"]
    after = verification.add_test_results("pizza", verification_id, PHPUNIT, uploaded_by="u1", store=store,
                                          registry=_Registry())
    assert after["verdict"] == "block" and after["tests"]["state"] == "failed"
    # Clause 14: bound to the candidate's tree signature, uploader and time.
    results = after["tests"]["results"]
    assert results["candidate"]["tree_signature"] == "wt_" + "e" * 64 and results["uploaded_by"] == "u1"
    blockers = [f for f in after["findings"] if f["category"] == "tests" and f["effect"] == "blocks"]
    assert [f["evidence"][0]["name"] for f in blockers] == ["testTax"]
    # A failing test that does not reach changed code needs attention, not a block.
    assert [f["effect"] for f in after["findings"] if "testMail" in f["summary"]] == ["needs_acceptance"]


def test_tests_passing_upload_and_refusals(tmp_path):
    store, verification_id = _verification(tmp_path, [])
    passing = '<testsuite><testcase classname="A" name="t"/></testsuite>'
    read = verification.add_test_results("pizza", verification_id, passing, store=store, registry=_Registry())
    assert (read["verdict"], read["tests"]["state"]) == ("pass", "passed")
    assert not [row for row in read["unverified"] if row["name"] == "tests"]
    # The weakened-test check is a different check: it keeps its own name and stays listed until it has run.
    assert [row["status"] for row in read["unverified"] if row["name"] == "test_changes"] == ["skipped"]
    names = [row["name"] for row in read["checks"]]
    assert "tests" not in names and len(names) == len(set(names))
    with pytest.raises(verification.RegressionRequestError, match="DOCTYPE"):
        verification.add_test_results("pizza", verification_id, '<!DOCTYPE x><testsuite/>', store=store)
    with pytest.raises(verification.RegressionRequestError, match="junit_xml is required"):
        verification.add_test_results("pizza", verification_id, "", store=store)
