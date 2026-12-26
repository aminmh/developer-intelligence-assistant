"""Project context: sections with sources, failures named per section, a 10-minute cache per revision (45-48)."""
from handoff import context


def test_each_section_answers_on_its_own_and_carries_sources():
    context.clear_cache()

    def broken(_p, _h):
        raise OSError("disk")

    def unavailable(_p, _h):
        raise context.Unavailable("no_plan")

    result = context.project_context("shop", head={"revision_id": "rev_1"}, sections={
        "rules": lambda p, h: [{"title": "Refunds", "source": {"kind": "rule_doc", "id": "d1"}}],
        "plan_tasks": unavailable, "owners": broken})
    assert result["sections"]["rules"]["status"] == "complete"
    assert result["sections"]["plan_tasks"] == {"status": "unavailable", "reason": "no_plan", "items": []}
    assert result["sections"]["owners"]["reason"] == "source_failed"
    assert all("source" in item or "link" in item
               for section in result["sections"].values() for item in section["items"])


def test_context_is_cached_ten_minutes_per_revision_and_not_stored():
    context.clear_cache()
    calls, clock = [], [0.0]

    def section(_p, head):
        calls.append(head["revision_id"])
        return []

    def run(revision):
        return context.project_context("shop", head={"revision_id": revision}, sections={"rules": section},
                                       now=lambda: clock[0])

    run("rev_1")
    run("rev_1")
    run("rev_2")
    clock[0] += context.CACHE_SECONDS + 1
    run("rev_1")
    assert calls == ["rev_1", "rev_2", "rev_1"]
    assert len(context._cache.entries) == 1


def test_owners_combine_the_owner_map_and_commit_authors(monkeypatch):
    import infra.commit_history as history
    from handoff import items

    class CheckIns:
        def owner_map(self, _project):
            return {"payments/": "alice"}

    class Ready:
        check_ins = CheckIns()

    monkeypatch.setattr(items.Stores, "ready", lambda self: Ready())
    monkeypatch.setattr(history, "load_for_revision", lambda p, h: b"x")
    monkeypatch.setattr(history, "read_range", lambda data, head, base: {"commits": [
        {"author_name": "Bob", "author_email": "b@x", "files": ["payments/a.py", "README.md"]},
        {"author_name": "Bob", "author_email": "b@x", "files": ["payments/b.py"]}]})
    owners = context._owners("shop", {"revision_id": "rev_1", "commit_sha": "a" * 40})
    by_area = {row["area"]: row for row in owners}
    assert by_area["payments/"]["owners"] == ["alice"]
    assert by_area["payments"]["owners"] == ["Bob"]
    assert by_area["payments"]["sources"] == [{"kind": "commit_history", "id": "a" * 40}]
