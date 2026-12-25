"""The test tools for coding agents (@.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses
22-26, 29, Failure 2-4). Handlers take their collaborators as arguments, so no revision is indexed here."""

from __future__ import annotations

import pytest

from agent_tools import testing as tools
from agent_tools.types import ToolCallRejected, ToolContext
from bootstrap.service import BootstrapError
from regression.store import RegressionStore

CONTEXT = ToolContext(workflow="chat", project_id="pizza", revision_id="rev_b", commit_sha="abc123")
UNIT = {"rank": 1, "kind": "route", "method": "GET", "path": "/orders/{id}", "handler": "OrderController::show",
        "file": "src/OrderController.php", "function": "show", "priority": 80, "risk": 80,
        "reasons": ["changed in 12 commits"], "tested_by": [], "factors": {"churn": 1.0}, "events": 0}


@pytest.fixture
def store(tmp_path):
    return RegressionStore(tmp_path / "r.sqlite")


def _rank(project_id, revision_id):
    return {"routes": [dict(UNIT, rank=i, path=f"/orders/{i}") for i in range(1, 31)], "pages": [],
            "files": [{"file": "a", "priority": 1}], "counts": {"routes": 30}, "factors": {"churn": True},
            "history": None, "notes": ["Sentry is not connected"]}


def _done(store, base="rev_a", candidate="rev_b", report_extra=None):
    check = store.create("pizza", base, candidate)
    store.save("pizza", check["check_id"], state="done", report={**check["report"], **(report_extra or {})})
    return check["check_id"]


def _verified(*, mutation=None):
    return {"tests": [{"name": "a", "verdict": "stable", "behavior_changed": False},
                      {"name": "b", "verdict": "wrong_on_base", "behavior_changed": False},
                      {"name": "c", "verdict": "stable", "behavior_changed": True}],
            "counts": {"stable": 2},
            "change_coverage": {"executable": 10, "covered": 7, "rate": 0.7, "not_in_report": 0, "files": [
                {"file": "src/Order.php", "changed": 6, "executable": 5, "covered": 2, "missed_lines": [4, 9, 12]},
                {"file": "src/Done.php", "changed": 5, "executable": 5, "covered": 5, "missed_lines": []}]},
            "mutation": mutation, "tests_to_run": [{"file": "tests/OrderTest.php", "why": ["calls Order::total"]}],
            "reports": [], "notes": []}


# --- test_targets ---------------------------------------------------------------------------------------

def test_targets_rank_with_reasons_and_name_what_they_answer_for(store):
    out = tools.test_targets({"limit": 5}, CONTEXT, rank=_rank, store=store, baselines=lambda *_: [])
    assert out["state"] == "done" and [row["rank"] for row in out["routes"]] == [1, 2, 3, 4, 5]
    assert "factors" not in out["routes"][0] and out["routes"][0]["reasons"] == ["changed in 12 commits"]
    # Clause 29: the project, the commit or revision, and the check.
    assert (out["project_id"], out["revision_id"], out["commit_sha"], out["check_id"]) == ("pizza", "rev_b", "abc123", None)
    assert out["notes"] == ["Sentry is not connected"]
    with pytest.raises(ToolCallRejected):
        tools.test_targets({"limit": 0}, CONTEXT, rank=_rank, store=store)


def test_targets_add_uncovered_changes_survivors_and_tests_to_run_from_a_check(store):
    check_id = _done(store)
    mutation = {"tool": "mutation-testing-report-schema", "score": 0.5, "totals": {},
                "survivors": [{"file": "src/Order.php", "line": 9, "mutator": "GreaterThan", "replacement": "a >= b",
                               "extra": "dropped"}]}
    out = tools.test_targets({"base_revision_id": "rev_a"}, CONTEXT, rank=_rank, store=store,
                             verify=lambda *_: _verified(mutation=mutation), baselines=lambda *_: [])
    assert out["check_id"] == check_id
    assert out["uncovered_changes"] == [{"file": "src/Order.php", "lines": [4, 9, 12],
                                         "reason": "3 changed lines no uploaded coverage run reached"}]
    assert out["survivors"] == [{"file": "src/Order.php", "line": 9, "mutator": "GreaterThan", "replacement": "a >= b"}]
    assert out["tests_to_run"] == [{"file": "tests/OrderTest.php", "why": ["calls Order::total"]}]
    # Failure clause 4: totals-only reports say survivors are not available.
    note = "mutmut's statistics hold totals only, so survivors are not available from this tool."
    mutmut = tools.test_targets({"check_id": check_id}, CONTEXT, rank=_rank, store=store, baselines=lambda *_: [],
                                verify=lambda *_: _verified(mutation={"tool": "mutmut", "survivors": [], "survivors_note": note}))
    assert mutmut["survivors"] == [] and note in mutmut["notes"]
    none = tools.test_targets({"check_id": check_id}, CONTEXT, rank=_rank, store=store, baselines=lambda *_: [],
                              verify=lambda *_: _verified())
    assert any("No mutation report" in n for n in none["notes"])


def test_targets_point_routes_with_a_recorded_baseline_at_their_characterization_tests(store):
    """Clause 23: a download location, never the recorded responses."""
    recorded = [{"baseline_id": "bl_new", "routes": {("GET", "/orders/1")}},
                {"baseline_id": "bl_old", "routes": {("GET", "/orders/1"), ("GET", "/orders/2")}}]
    out = tools.test_targets({}, CONTEXT, rank=_rank, store=store, baselines=lambda *_: recorded)
    first, second, third = out["routes"][:3]
    assert first["characterization_tests"]["baseline_id"] == "bl_new"
    assert first["characterization_tests"]["request"] == "POST /projects/pizza/baselines/bl_new/tests?format=zip"
    assert second["characterization_tests"]["baseline_id"] == "bl_old" and "characterization_tests" not in third
    assert "body" not in str(out) and "response" not in str(first)


def test_every_tool_answers_not_indexed_with_the_commit(store):
    """Failure clause 2."""
    unindexed = ToolContext(workflow="chat", project_id="pizza", commit_sha="deadbeef")
    out = tools.test_targets({}, unindexed, rank=_rank, store=store)
    assert out["state"] == "not_indexed" and out["commit_sha"] == "deadbeef" and "deadbeef" in out["detail"]
    assert tools.test_changes({"base_revision_id": "rev_a"}, unindexed, store=store)["state"] == "not_indexed"
    with pytest.raises(ToolCallRejected):
        tools.test_verification({"base_revision_id": "rev_a"}, unindexed, store=store)


# --- test_changes ---------------------------------------------------------------------------------------

def test_changes_returns_the_check_findings_and_gaps(store):
    section = {"state": "done", "findings": [{"signal": "test_skipped", "file": "tests/a.py", "test_id": "t"}],
               "gaps": [{"language": "php", "file": "", "reason": "no provider"}], "counts": {"test_skipped": 1}}
    check_id = _done(store, report_extra={"test_changes": section})
    out = tools.test_changes({"base_revision_id": "rev_a"}, CONTEXT, store=store)
    assert (out["state"], out["check_id"], out["revision_id"], out["base_revision_id"]) == ("done", check_id, "rev_b", "rev_a")
    assert out["findings"] == section["findings"] and out["gaps"] == section["gaps"]
    by_id = tools.test_changes({"check_id": check_id}, ToolContext(workflow="chat", project_id="pizza"), store=store)
    assert by_id["findings"] == section["findings"] and by_id["revision_id"] == "rev_b"
    assert tools.test_changes({"base_revision_id": "rev_x"}, CONTEXT, store=store)["state"] == "none"
    assert tools.test_changes({"check_id": "missing"}, CONTEXT, store=store)["state"] == "none"
    with pytest.raises(ToolCallRejected):
        tools.test_changes({}, CONTEXT, store=store)


def test_changes_and_verification_answer_a_running_check_with_its_state(store):
    """Failure clause 3."""
    check = store.create("pizza", "rev_a", "rev_b")
    changes = tools.test_changes({"base_revision_id": "rev_a"}, CONTEXT, store=store)
    assert (changes["state"], changes["check_id"]) == ("pending", check["check_id"])
    verified = tools.test_verification({"base_revision_id": "rev_a"}, CONTEXT, store=store,
                                       verify=lambda *_: pytest.fail("must not verify a running check"))
    assert (verified["state"], verified["check_id"]) == ("pending", check["check_id"])


# --- test_verification ----------------------------------------------------------------------------------

def test_verification_finds_the_pair_check_and_puts_changed_behavior_first(store):
    assert tools.test_verification({"base_revision_id": "rev_a"}, CONTEXT, store=store)["state"] == "none"
    check_id = _done(store)
    seen = []

    def verify(store_, project_id, check):
        seen.append(check)
        return _verified(mutation={"tool": "x", "score": 0.5, "totals": {}, "survivors": [],
                                   "changed_lines": {"survivors": 1, "rows": [], "note": "n"}})

    out = tools.test_verification({"base_revision_id": "rev_a"}, CONTEXT, store=store, verify=verify)
    assert seen == [check_id] and [row["name"] for row in out["tests"]] == ["c", "b", "a"]
    assert (out["project_id"], out["revision_id"], out["check_id"]) == ("pizza", "rev_b", check_id)
    assert out["change_coverage"] == {"executable": 10, "covered": 7, "rate": 0.7, "not_in_report": 0}
    assert out["mutation"]["changed_lines"]["survivors"] == 1

    def refuse(*_args):
        raise BootstrapError("The reports could not be read.")

    assert tools.test_verification({"check_id": check_id}, CONTEXT, store=store, verify=refuse)["state"] == "unavailable"
    assert tools.test_verification({"check_id": "missing"}, CONTEXT, store=store)["state"] == "none"
    with pytest.raises(ToolCallRejected):
        tools.test_verification({}, CONTEXT, store=store)


def test_survivors_on_changed_lines_match_by_path_suffix():
    from bootstrap.service import _survivors_on

    changed = {"src/Order.php": {9, 10}}
    rows = [{"file": "/work/app/src/Order.php", "line": 9}, {"file": "src/Order.php", "line": 3},
            {"file": "C:\\work\\src\\Order.php", "line": 10}, {"file": "other/Order.php", "line": 9}]
    out = _survivors_on(changed, rows)
    assert out["survivors"] == 2 and [r["line"] for r in out["rows"]] == [9, 10]


# --- upload_test_report ---------------------------------------------------------------------------------

def test_upload_is_side_effecting_so_the_chat_waits_for_approval(store):
    """Clause 26: the runtime asks the user before any side-effecting call; the definition says which."""
    import main  # noqa: F401 — registers the features' tools, as the running app does
    from agent_tools.builtins import builtin_tools

    names = {d.name: d for d in builtin_tools()}
    assert names["upload_test_report"].effect == "side_effecting"
    assert {names[n].effect for n in ("test_targets", "test_changes", "test_verification")} == {"read_only"}
    assert "test_priorities" not in names and sum(d.name == "test_verification" for d in builtin_tools()) == 1


def test_upload_stores_the_report_for_the_check(store):
    check_id = _done(store)
    out = tools.upload_test_report({"check_id": check_id, "role": "base", "label": "agent run",
                                    "content": '<testsuite><testcase classname="a" name="b"/></testsuite>'},
                                   CONTEXT, store=store)
    assert out["state"] == "stored" and out["check_id"] == check_id and out["report"]["kind"] == "junit"
    [saved] = store.reports("pizza", check_id)
    assert saved["created_by"] == tools.CHAT_UPLOADER and saved["label"] == "agent run"
    refused = tools.upload_test_report({"check_id": check_id, "role": "base", "content": "not a report"},
                                       CONTEXT, store=store)
    assert refused["state"] == "refused"
    assert tools.upload_test_report({"check_id": "missing", "role": "base", "content": "<testsuite/>"},
                                    CONTEXT, store=store)["state"] == "none"
    with pytest.raises(ToolCallRejected):
        tools.upload_test_report({"role": "base", "content": "x"}, CONTEXT, store=store)


def test_chat_pauses_the_upload_for_approval_before_storing(store, tmp_path, monkeypatch):
    """Clause 26, through the agent runtime: the call pauses and nothing is stored until the user approves."""
    import agent_tools.approvals as approvals
    import agent_tools.runtime as runtime
    from agent_tools.approvals import ApprovalStore
    from agent_tools.limits import ToolLimits
    from agent_tools.registry import ToolRegistry
    from tests.test_tool_approvals import _call, _Fake

    monkeypatch.setenv("AGENT_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(approvals, "_checkpoint_conn", None)
    monkeypatch.setattr(runtime, "_overview_for", lambda context: "")
    monkeypatch.setattr(tools, "_store", lambda: store)
    check_id = _done(store)
    args = {"check_id": check_id, "role": "base", "content": "<testsuite/>"}
    registry = ToolRegistry(builtins=tools.TESTING_TOOLS, managed_loader=lambda: [])
    try:
        events = list(runtime.stream_agent_answer(
            "Upload my JUnit report", "system", CONTEXT, registry=registry, limits=ToolLimits(),
            model=_Fake(responses=[_call("upload_test_report", args)]),
            run_meta={"owner": "alice", "question": "q", "route": "chat", "extras": {}}))
        assert [e["type"] for e in events] == ["tool_started", "approval_required", "agent_paused"]
        assert store.reports("pizza", check_id) == []
        approval = ApprovalStore().get(events[1]["approval_id"])
        assert approval.calls[0]["name"] == "upload_test_report" and approval.calls[0]["arguments"] == args
    finally:
        if approvals._checkpoint_conn is not None:
            approvals._checkpoint_conn.close()


# --- the HTTP call the IDE routes forward to (clauses 27-29, Failure 2) -----------------------------------

def test_tool_endpoint_runs_the_chat_handler_for_a_commit(store, monkeypatch):
    from fastapi import HTTPException

    import testguard.http as http

    class Registry:
        def get(self, project_id, commit):
            return {"state": "ready", "revision_id": "rev_b"} if commit == "a" * 40 else {"state": "awaiting_source"}

    monkeypatch.setattr("telemetry.registry.default_registry", lambda: Registry())
    monkeypatch.setattr(tools, "_store", lambda: store)
    check_id = _done(store, report_extra={"test_changes": {"state": "done", "findings": [], "gaps": [], "counts": {}}})
    out = http.run_tool("pizza", "test_changes", {"commit_sha": "a" * 40, "arguments": {"base_revision_id": "rev_a"}}, "alice")
    assert (out["state"], out["check_id"], out["revision_id"], out["commit_sha"]) == ("done", check_id, "rev_b", "a" * 40)
    unindexed = http.run_tool("pizza", "test_targets", {"commit_sha": "b" * 40, "arguments": {}}, "alice")
    assert unindexed["state"] == "not_indexed" and unindexed["commit_sha"] == "b" * 40
    with pytest.raises(HTTPException) as refused:
        http.run_tool("pizza", "test_targets", {"arguments": {"limit": "many"}}, "alice")
    assert refused.value.status_code == 422 and "limit" in refused.value.detail
    # A report larger than the chat's 32 KB argument cap is accepted here, and the uploader is recorded.
    junit = "<testsuite>" + '<testcase classname="a" name="b"/>' * 2000 + "</testsuite>"
    stored = http.run_tool("pizza", "upload_test_report",
                           {"revision_id": "rev_b", "arguments": {"check_id": check_id, "role": "base", "content": junit}}, "alice")
    assert stored["state"] == "stored" and len(junit) > 32_768
    assert store.reports("pizza", check_id)[0]["created_by"] == "alice"
