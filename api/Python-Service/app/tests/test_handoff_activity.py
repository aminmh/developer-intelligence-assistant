"""Agent activity summary (work-log spec 14, 25-27, F4) and its place in briefs and drafts."""
import pytest

from handoff import activity, work_log
from handoff.store import HandoffStore


class Regression:
    """Verifications by creator and time, each with a verdict."""

    def __init__(self, rows):
        self.rows = rows

    def list_verifications(self, project_id, *, since=None, until=None, created_by=None, limit=200):
        return [row for row in self.rows if (not since or row["created_at"] > since) and (not until or row["created_at"] <= until)
                and (not created_by or row["created_by"] == created_by)]


def row(vid, by, at, verdict, tests="not_run"):
    return {"verification_id": vid, "created_by": by, "created_at": f"2026-12-{at:02d}T00:00:00+00:00",
            "intent": {"summary": f"intent {vid}"}, "_verdict": verdict, "_tests": tests}


@pytest.fixture
def handoffs(tmp_path):
    return HandoffStore(tmp_path / "handoffs.sqlite")


def sources(rows, handoffs):
    return activity.ActivitySources(regression=lambda: Regression(rows),
                                    verdict=lambda p, r, s: {"verdict": r["_verdict"], "tests": r["_tests"]},
                                    handoffs=lambda: handoffs)


def test_verifications_in_range_with_unfinished_ones_marked(handoffs):
    rows = [row("v1", "alice", 2, "attention"), row("v2", "bob", 3, "block"), row("v3", "alice", 4, "pass", "passed"),
            row("v4", "carol", 5, "attention"), row("v0", "alice", 1, "pass")]
    entry = work_log.record(handoffs, "shop", "alice", {"goal": "g", "done": "d", "verification_ids": ["v1"]},
                            scanner=lambda f, t: False, verifications=lambda p, ids: set(ids))
    result = activity.summary("shop", "2026-12-01T12:00:00+00:00", sources=sources(rows, handoffs))
    by_id = {item["verification_id"]: item for item in result["verifications"]}
    assert result["status"] == "complete" and set(by_id) == {"v1", "v2", "v3", "v4"}
    assert by_id["v1"]["possibly_unfinished"] is False  # alice passed later (v3)
    assert by_id["v2"]["possibly_unfinished"] is True and by_id["v4"]["possibly_unfinished"] is True
    assert by_id["v3"]["tests"] == "passed" and by_id["v1"]["intent_summary"] == "intent v1"
    assert by_id["v1"]["work_log_ids"] == [entry["entry_id"]]
    assert all(item["source"] == {"kind": "verification", "id": item["verification_id"]} for item in by_id.values())


def test_a_draft_summary_has_only_the_authors_verifications(handoffs):
    rows = [row("v1", "alice", 2, "attention"), row("v2", "bob", 3, "block")]
    result = activity.summary("shop", None, author="alice", sources=sources(rows, handoffs))
    assert [item["verification_id"] for item in result["verifications"]] == ["v1"]


def test_an_unavailable_regression_store_is_reported(handoffs, monkeypatch):
    def broken():
        raise OSError("gone")

    result = activity.summary("shop", None, sources=activity.ActivitySources(regression=broken, handoffs=lambda: handoffs))
    assert result == {"status": "unavailable", "reason": "regression_store_unavailable", "verifications": []}
    monkeypatch.setattr(activity, "summary", lambda *args, **kwargs: result)
    with pytest.raises(activity.ActivityUnavailable):  # the brief marks only this section unavailable
        activity.brief_section("shop", "", "alice")


def test_the_tests_value_is_one_of_three():
    assert activity._tests({"state": "not_run"}) == "not_run"
    assert activity._tests({"state": "uploaded", "results": {"failed": 2}}) == "failed"
    assert activity._tests({"state": "uploaded", "results": {"passed": 4}}) == "passed"


def test_the_real_regression_store_lists_verifications_by_creator_and_range(tmp_path):
    from regression.store import RegressionStore

    store = RegressionStore(tmp_path / "regression.sqlite")
    check = store.create("shop", "rev_a", "rev_b")
    first = store.create_verification("shop", check["check_id"], "rev_a", "rev_b", {"summary": "one"}, created_by="alice")
    store.create_verification("shop", check["check_id"], "rev_a", "rev_b", {"summary": "two"}, created_by="bob")
    store.create_verification("other", check["check_id"], "rev_a", "rev_b", {}, created_by="alice")
    assert [v["intent"]["summary"] for v in store.list_verifications("shop")] == ["one", "two"]
    assert [v["created_by"] for v in store.list_verifications("shop", created_by="alice")] == ["alice"]
    assert store.list_verifications("shop", since=first["created_at"], created_by="alice") == []


def test_an_entry_shows_its_verifications_current_verdict(handoffs):
    class Store(Regression):
        def get_verification(self, project_id, vid):
            for row in self.rows:
                if row["verification_id"] == vid:
                    return row
            raise KeyError(vid)

    rows = [row("v1", "alice", 2, "attention", "failed")]
    src = activity.ActivitySources(regression=lambda: Store(rows), verdict=lambda p, r, s: {"verdict": r["_verdict"], "tests": r["_tests"]},
                                   handoffs=lambda: handoffs)
    shown = activity.with_verdicts("shop", [{"entry_id": "wl_1", "verification_ids": ["v1", "gone"]}], sources=src)
    assert shown[0]["verifications"] == [{"verification_id": "v1", "verdict": "attention", "tests": "failed"},
                                         {"verification_id": "gone", "verdict": "unknown", "tests": "not_run"}]
