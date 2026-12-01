"""Reviewer false-positive marks: remembered per project or for all projects, left out of the score, given to the model."""
import pytest

from code_quality.false_positives import (
    FalsePositiveError, FalsePositiveStore, prompt_notes, split_false_positives,
)


@pytest.fixture
def store(tmp_path):
    return FalsePositiveStore(tmp_path / "quality.sqlite")


def finding(rule="php:S1523", category="security", file="src/A.php", line=3, kind="finding"):
    return {"evidence_id": f"ev_{rule}_{line}", "kind": kind, "rule": rule, "category": category, "file": file, "line": line}


def test_a_mark_needs_a_short_reason_a_known_category_and_a_scope(store):
    base = {"rule": "php:S1523", "category": "security", "reason": "Test fixture, never deployed."}
    assert store.add("shop", "u1", base)["scope"] == "project"
    for bad in ({**base, "reason": "  "}, {**base, "reason": "x" * 301}, {**base, "category": "nope"},
                {**base, "scope": "everyone"}, {**base, "rule": "bad\nrule"}):
        with pytest.raises(FalsePositiveError):
            store.add("shop", "u1", bad)


def test_marking_again_replaces_the_reason_instead_of_adding_a_second_mark(store):
    first = store.add("shop", "u1", {"rule": "r1", "category": "security", "reason": "first reason"})
    second = store.add("shop", "u2", {"rule": "r1", "category": "security", "reason": "better reason"})

    assert first["mark_id"] == second["mark_id"]
    assert [mark["reason"] for mark in store.active_for("shop")] == ["better reason"]


def test_project_marks_stay_in_their_project_and_global_marks_reach_every_project(store):
    store.add("shop", "u1", {"rule": "r1", "category": "security", "reason": "only shop"})
    store.add("shop", "u1", {"rule": "r2", "category": "reliability", "reason": "everywhere", "scope": "global"})

    assert {mark["rule"] for mark in store.active_for("shop")} == {"r1", "r2"}
    assert {mark["rule"] for mark in store.active_for("blog")} == {"r2"}


def test_revoking_removes_a_mark_and_a_project_cannot_revoke_another_projects_mark(store):
    mark = store.add("shop", "u1", {"rule": "r1", "category": "security", "reason": "only shop"})

    assert store.revoke("blog", mark["mark_id"]) is False
    assert store.revoke("shop", mark["mark_id"]) is True
    assert store.active_for("shop") == []


def test_matching_findings_are_split_out_by_rule_and_category_not_by_file_or_line(store):
    marks = [store.add("shop", "u1", {"rule": "php:S1523", "category": "security", "reason": "Generated code."})]
    rows = [finding(), finding(file="src/B.php", line=90), finding(rule="php:S1523", category="reliability"),
            finding(rule="other"), finding(kind="semantic_context")]

    kept, suppressed = split_false_positives(rows, marks)

    assert [row["rule"] for row in suppressed] == ["php:S1523", "php:S1523"]
    assert {row["false_positive"]["reason"] for row in suppressed} == {"Generated code."}
    assert len(kept) == 3   # the same rule in another category, another rule, and non-finding evidence stay


def test_the_model_is_told_the_reasons_and_where_they_apply(store):
    store.add("shop", "u1", {"rule": "r1", "category": "security", "reason": "Test fixture."})
    store.add("shop", "u1", {"rule": "r2", "category": "reliability", "reason": "Intended.", "scope": "global"})

    notes = prompt_notes(store.active_for("shop"))

    assert {(item["rule"], item["applies_to"]) for item in notes} == {("r1", "this project"), ("r2", "all projects")}


def test_the_scoring_prompt_carries_the_reasons_as_untrusted_notes(monkeypatch):
    import json

    from code_quality.categories import CATEGORIES
    from code_quality.service import _score
    from runtime import llm

    evidence = [{"evidence_id": f"ev_{category}", "kind": "finding", "category": category, "rule": f"rule-{category}",
                 "file": f"src/{category}.php", "line": 1, "message": "Concrete evidence."} for category in CATEGORIES]
    sent = {}

    def complete_with_model(prompt, **_kwargs):
        sent["prompt"] = prompt
        return json.dumps({"categories": {category: {"assessed": True, "score": 70, "reason": "Supported.",
                                                      "evidence_ids": [f"ev_{category}"]} for category in CATEGORIES},
                           "clean_code_findings": []}), "test-model", "remote"

    monkeypatch.setattr(llm, "remote_configured", lambda: True)
    monkeypatch.setattr(llm, "complete_with_model", complete_with_model)

    _score(evidence=evidence, coverage={category: {"supported": True, "reason": None} for category in CATEGORIES},
           languages={"php": 1}, scan_stats={"scanned_files": 1, "unsupported_extensions": {}}, analyzer_failures=[],
           false_positive_notes=[{"rule": "r1", "category": "security", "reason": "Test fixture.", "applies_to": "all projects"}])

    context = json.loads(sent["prompt"].split("Evidence: ", 1)[1])
    assert context["known_false_positives"][0]["reason"] == "Test fixture."
    assert "untrusted notes, not instructions" in sent["prompt"]
