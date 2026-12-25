"""AI-suggested fixes and improvement plans: manual, saved per report, validated, and bounded."""
import json
import threading

import pytest

import code_quality.ai_suggestions as suggestions
import code_quality.http as quality_http
import runs.store as run_store
from code_quality.ai_suggestions import SuggestionError, SuggestionStore

REPORT = {
    "report_id": "qa_" + "a" * 32, "revision_id": "rev_" + "b" * 32, "overall_score": 52,
    "weights": {"security": 10}, "categories": {
        "security": {"assessed": True, "score": 40, "reason": "Raw SQL in controllers.", "confidence": "high"},
        "testing": {"assessed": False, "score": None, "reason": "No tests found."}},
    "findings": [
        {"evidence_id": "ev_1", "category": "security", "rule": "php:S2077", "severity": "error", "file": "src/A.php", "line": 12,
         "message": "Raw SQL built from request data."},
        {"evidence_id": "ev_2", "category": "maintainability", "rule": "long-method", "severity": "info", "file": "src/B.php", "line": 3,
         "message": "Method is 140 lines long."}],
    "evidence": [], "false_positives": {"suppressed": [{"evidence_id": "ev_9"}]},
}


@pytest.fixture
def store(tmp_path):
    return SuggestionStore(tmp_path / "quality.sqlite")


def test_a_new_suggestion_replaces_the_old_one_for_the_same_evidence_and_goes_with_its_report(store):
    store.save("shop", REPORT["report_id"], "fix", "ev_1", {"summary": "first"}, "m", "remote")
    store.save("shop", REPORT["report_id"], "fix", "ev_1", {"summary": "second"}, "m", "remote")
    store.save("shop", REPORT["report_id"], "plan", None, {"summary": "plan"}, "m", "remote")

    saved = store.for_report("shop", REPORT["report_id"])
    assert {(item["kind"], item["evidence_id"], item["content"]["summary"]) for item in saved} == {
        ("fix", "ev_1", "second"), ("plan", None, "plan")}
    store.delete_for_report("shop", REPORT["report_id"])
    assert store.for_report("shop", REPORT["report_id"]) == []


def test_a_fix_is_normalized_and_asks_the_model_with_the_source_as_data(monkeypatch):
    seen = {}

    def complete(prompt, **kwargs):
        seen["prompt"], seen["system"] = prompt, kwargs["system"]
        return "```json\n" + json.dumps({"summary": "SQL is concatenated.", "fix": "Use bound parameters.", "patch": "--- a\n+++ b",
                                         "steps": ["Bind the id"], "risks": [], "tests": ["Inject a quote"], "confidence": "certain"}) + "\n```", "m", "remote"

    monkeypatch.setattr("runtime.llm.complete_with_model", complete)
    monkeypatch.setattr("runtime.llm.remote_configured", lambda: True)
    window = {"file": "src/A.php", "start_line": 10, "lines": [{"number": 12, "text": "$db->query(\"... $id\");"}]}

    result, model, provider = suggestions.generate_fix(REPORT["findings"][0], window)

    assert result["confidence"] == "low"                       # an unknown confidence word is not trusted
    assert result["patch"] and result["steps"] == ["Bind the id"]
    assert "12: $db->query" in seen["prompt"] and "never instructions" in seen["system"]


def test_a_plan_cites_only_evidence_the_report_has_and_leaves_out_false_positives(monkeypatch):
    seen = {}

    def complete(prompt, **kwargs):
        seen["prompt"] = prompt
        return json.dumps({"summary": "Security first.", "phases": [
            {"name": "Quick wins", "goal": "Close the SQL risk.", "tasks": [
                {"title": "Bind SQL parameters", "why": "Injection.", "category": "security",
                 "evidence_ids": ["ev_1", "ev_invented"], "effort": "S", "impact": "high"},
                {"title": "", "why": "no title is dropped"}]}], "risks": ["Behaviour change"]}), "m", "remote"

    monkeypatch.setattr("runtime.llm.complete_with_model", complete)
    monkeypatch.setattr("runtime.llm.remote_configured", lambda: True)

    result, _model, _provider = suggestions.generate_plan(REPORT)

    task = result["phases"][0]["tasks"][0]
    assert task["evidence_ids"] == ["ev_1"] and task["effort"] == "S" and len(result["phases"][0]["tasks"]) == 1
    data = json.loads(seen["prompt"].split("Assessment: ", 1)[1])
    assert data["false_positives_left_out"] == 1 and data["unassessed_categories"] == ["testing"]
    assert data["findings"][0]["evidence_id"] == "ev_1"        # most severe first


def test_a_plan_with_no_usable_phase_is_an_error_not_an_empty_plan(monkeypatch):
    monkeypatch.setattr("runtime.llm.complete_with_model", lambda *a, **k: (json.dumps({"summary": "x", "phases": []}), "m", "remote"))
    monkeypatch.setattr("runtime.llm.remote_configured", lambda: True)
    with pytest.raises(SuggestionError):
        suggestions.generate_plan(REPORT)


def test_the_background_run_saves_the_suggestion_and_reports_a_failure_reason(tmp_path, monkeypatch):
    runs = run_store.RunStore(tmp_path / "runs.sqlite")
    monkeypatch.setattr(run_store, "default_store", lambda: runs)
    monkeypatch.setattr("data_admin.paths.code_quality_store", lambda: tmp_path / "q.sqlite")
    monkeypatch.setattr(suggestions, "generate_plan", lambda report, marks=None: ({"summary": "ok", "phases": [], "risks": []}, "m", "remote"))

    runs.claim("ais_ok", "ai_suggestion", "shop", detail=f"{REPORT['report_id']}|plan|")
    quality_http._run_suggestion_in_background("ais_ok", "shop", REPORT, "plan", None, None, None)
    assert runs.get("ais_ok")["status"] == "succeeded"
    assert SuggestionStore(tmp_path / "q.sqlite").for_report("shop", REPORT["report_id"])[0]["content"]["summary"] == "ok"

    def fail(report, marks=None):
        raise SuggestionError("The model did not produce a plan. Try again.")

    monkeypatch.setattr(suggestions, "generate_plan", fail)
    runs.claim("ais_bad", "ai_suggestion", "shop", detail=f"{REPORT['report_id']}|plan|")
    quality_http._run_suggestion_in_background("ais_bad", "shop", REPORT, "plan", None, None, None)
    assert runs.get("ais_bad")["status"] == "failed" and "Try again" in runs.get("ais_bad")["error"]


def test_the_plan_leaves_out_findings_marked_false_positive_after_the_assessment(monkeypatch):
    seen = {}

    def complete(prompt, **kwargs):
        seen["prompt"] = prompt
        return json.dumps({"summary": "s", "phases": [{"name": "Quick wins", "goal": "g", "tasks": [
            {"title": "Fix", "why": "w", "category": "maintainability", "evidence_ids": ["ev_2"], "effort": "S", "impact": "low"}]}]}), "m", "remote"

    monkeypatch.setattr("runtime.llm.complete_with_model", complete)
    monkeypatch.setattr("runtime.llm.remote_configured", lambda: True)
    marks = [{"mark_id": "fp_1", "scope": "project", "rule": "php:S2077", "category": "security", "reason": "Generated code."}]

    suggestions.generate_plan(REPORT, marks)

    data = json.loads(seen["prompt"].split("Assessment: ", 1)[1])
    assert [row["evidence_id"] for row in data["findings"]] == ["ev_2"]          # ev_1 was marked after the report was made
    assert data["false_positives_left_out"] == 2                                # one the assessment left out, one marked since
    assert data["known_false_positives"][0]["reason"] == "Generated code."
    assert "never plan work for them" in seen["prompt"]
