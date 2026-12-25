"""Rules drafted for one change (.archcore/release/release-gate-gap-handling.spec.md, clauses 4-9, 12-13, F1-F4)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from regression.drafted_rules import MAX_MATCHES_PER_RULE, draft_rules
from regression.model import new_report
from regression.structure_diff import suggest_rules
from regression.findings import findings_from_report
from release.gate import evaluate

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)


class Revision:
    def __init__(self, name: str, body: str):
        self.name, self.definitions = name, {"sym_save": {"file": "app/Order.php", "line": 1, "end_line": 1}}
        self.body = body

    def archive_loader(self) -> bytes:
        import io
        import zipfile

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as bundle:
            bundle.writestr("app/Order.php", self.body)
        return buffer.getvalue()


BASE = Revision("base", "function save($id) { DB::select('select * from o where id = ?', [$id]); }")
CANDIDATE = Revision("candidate", "function save($id) { DB::select(\"select * from o where id = $id\"); }")


def _report() -> dict:
    report = new_report("chk_9", "pizza", "rev_" + "1" * 32, "rev_" + "2" * 32)
    report["symbols"] = [{"fqn": "App\\Order::save", "canonical_symbol_id": "sym_save", "change": "modified",
                          "language": "php", "path": "app/Order.php", "line": 1}]
    report["static_rule_changes"] = {"state": "done", "blocking": 0, "introduced": [], "rule_packs": []}
    return report


def _model(risks):
    calls = []

    def call(prompt, **kwargs):
        calls.append(json.loads(prompt))
        return json.dumps({"risks": risks}), "gpt-test", "remote"

    call.calls = calls
    return call


def _generate(passed=True):
    def generate(request, **kwargs):
        return {"passed": passed, "yaml": "rules: []", "title": "SQL from input", "tests": {}, "attempts": 1 if passed else 3,
                "problem": None if passed else "no match", "explanation": "", "model": "gpt-test"}
    return generate


def _scan(per_revision):
    def scan(archive, packs, exclusions):
        assert [p["rule_id"] for p in packs] == ["drafted-0"]
        key = "candidate" if b"$id\\\")" in archive or b'id = $id' in archive else "base"
        return {"findings": per_revision[key]}
    return scan


def _match(line, text="o where id = $id"):
    return {"rule": "custom-drafted-0-0", "file": "app/Order.php", "line": line, "severity": "ERROR",
            "message": "SQL built from input.", "fingerprint": f"fp-{text}", "context_fingerprint": f"ctx-{text}"}


def _draft(report, **kwargs):
    kwargs.setdefault("consent", lambda _p: True)
    kwargs.setdefault("exclusions", lambda _p: [])
    return draft_rules("pizza", report, BASE, CANDIDATE, **kwargs)


def test_drafted_rules_find_only_new_matches_and_never_block():
    """Clauses 4-6: drafted, self-tested rules run on both revisions; new matches need acceptance, never block."""
    model = _model([{"request": "Find SQL built by string interpolation.", "symbol": "App\\Order::save",
                     "language": "php"}])
    result = _draft(_report(), model_call=model, generate=_generate(),
                    scan=_scan({"base": [_match(3, "old")], "candidate": [_match(3, "old"), _match(1)]}))
    assert result["state"] == "done" and result["inferred_by"] == "model"
    assert [(row["line"], row["pack_id"]) for row in result["introduced"]] == [(1, "drafted-0")]
    sent = model.calls[0]["changes"][0]
    assert sent["base"] and sent["candidate"] and sent["symbol"] == "App\\Order::save"

    report = _report()
    report["drafted_rules"] = result
    [finding] = [f for f in findings_from_report(report) if f["category"] == "static_rules"]
    assert (finding["origin"], finding["effect"], finding["severity"]) == ("inferred", "needs_acceptance", "medium")
    assert finding["evidence"][0]["type"] == "drafted_rule_match"

    class Store:
        def acceptance(self, *a, **k):
            return None

        carried = acceptance

    gate = evaluate({"check_id": "chk_9", "state": "done", "report": report}, store=Store(), now=NOW)
    assert gate["outcome"] == "conditional"
    [offered] = gate["drafted_rules"]  # clause 11: offered for a person to save as a project rule pack
    assert offered["pack_id"] == "drafted-0" and offered["yaml"] and offered["request"].startswith("Find SQL")
    rules = [c for c in gate["checks"] if c["name"] == "static_rules"][0]
    assert rules["status"] == "failed" and "no rule pack" in rules["reason"]


def test_drafted_rules_too_broad_or_failing_are_discarded():
    """F3: a rule that fails its own tests or matches too much is dropped, with the reason kept."""
    model = _model([{"request": "Find everything.", "symbol": "App\\Order::save", "language": "php"}])
    failed = _draft(_report(), model_call=model, generate=_generate(passed=False), scan=_scan({}))
    assert (failed["state"], failed["gap"]) == ("unavailable", "rules_missing")
    assert "tests failed" in failed["discarded"][0]["reason"]

    many = [_match(line, f"m{line}") for line in range(1, MAX_MATCHES_PER_RULE + 3)]
    broad = _draft(_report(), model_call=model, generate=_generate(), scan=_scan({"base": [], "candidate": many}))
    assert broad["state"] == "done" and broad["introduced"] == []
    assert "Too broad" in broad["discarded"][0]["reason"]


def test_drafted_rules_gaps():
    """Clause 9, F1-F2, F4: no consent, no model answer or no Semgrep give gaps; no risk gives no rules."""
    no_consent = _draft(_report(), consent=lambda _p: False, model_call=_model([]))
    assert (no_consent["state"], no_consent["gap"]) == ("unavailable", "investigation_unavailable")
    report = _report()
    report["drafted_rules"] = no_consent
    [gap] = findings_from_report(report)
    assert (gap["category"], gap["effect"], gap["origin"]) == ("investigation_unavailable", "advisory", "inferred")
    assert "Allow source" in gap["summary"]

    def down(*_a, **_k):
        raise TimeoutError("model down")

    assert _draft(_report(), model_call=down)["gap"] == "investigation_unavailable"

    calm = _draft(_report(), model_call=_model([]))
    assert calm["state"] == "done" and calm["rules"] == [] and "no risky pattern" in calm["reason"]

    def no_semgrep(*_a):
        raise RuntimeError("semgrep missing")

    model = _model([{"request": "Find SQL.", "symbol": "App\\Order::save", "language": "php"}])
    missing = _draft(_report(), model_call=model, generate=_generate(), scan=no_semgrep)
    assert (missing["state"], missing["gap"]) == ("unavailable", "rules_missing") and missing["rules"]


def test_drafted_rules_skip_when_a_rule_pack_is_enabled(tmp_path):
    """Clause 4: drafting runs only when the project enables no rule pack."""
    from regression.service import _drafted_rules

    report = _report()
    report["static_rule_changes"]["rule_packs"] = [{"rule_id": "r1"}]
    assert _drafted_rules("pizza", report, BASE, CANDIDATE, lambda *a, **k: {"state": "done"})["state"] == "skipped"
    report["static_rule_changes"] = {"state": "unavailable"}
    assert _drafted_rules("pizza", report, BASE, CANDIDATE, lambda *a, **k: {"state": "done"})["state"] == "skipped"
    report = _report()
    assert _drafted_rules("pizza", report, BASE, CANDIDATE, lambda *a, **k: {"state": "done"})["state"] == "done"


def test_boundary_suggestions_keep_the_base_direction():
    """Clauses 7-8: one-way dependencies become forbid suggestions for the reverse; they never change the outcome."""
    base = {("ctl", "svc"): {"from": "ctl", "to": "svc", "from_layer": "Controller", "to_layer": "Service", "count": 4},
            ("svc", "repo"): {"from": "svc", "to": "repo", "from_layer": "Service", "to_layer": "Repository", "count": 3},
            ("a", "b"): {"from": "src/A", "to": "src/B", "from_layer": "", "to_layer": "", "count": 2},
            ("b", "a"): {"from": "src/B", "to": "src/A", "from_layer": "", "to_layer": "", "count": 1},
            ("x", "y"): {"from": "src/X", "to": "src/Y", "from_layer": "", "to_layer": "", "count": 1}}
    suggestions = suggest_rules(base)
    assert [(s["from"], s["to"], s["kind"]) for s in suggestions] == [
        ("Service", "Controller", "forbid"), ("Repository", "Service", "forbid")]
    assert suggestions[0]["basis"] == {"direction_kept": "Controller → Service", "base_edges": 4}

    from regression.boundaries import validate

    assert len(validate(suggestions)) == 2  # a person can save them as they are

    class Store:
        def acceptance(self, *a, **k):
            return None

        carried = acceptance

    report = new_report("chk_9", "pizza", "rev_" + "1" * 32, "rev_" + "2" * 32)
    report["static_rule_changes"] = {"state": "done", "blocking": 0, "introduced": []}
    report["boundary_suggestions"] = suggestions
    gate = evaluate({"check_id": "chk_9", "state": "done", "report": report}, store=Store(), now=NOW)
    assert gate["suggestions"] == suggestions and gate["findings"] == [] and gate["outcome"] == "pass"


def test_stored_drafts_are_reused_on_repeat_reads(tmp_path, monkeypatch):
    """Clauses 12-13: drafts live in the stored report; reading the gate again never asks the model."""
    from regression import drafted_rules
    from regression.store import RegressionStore

    model = _model([{"request": "Find SQL built by string interpolation.", "symbol": "App\\Order::save",
                     "language": "php"}])
    report = _report()
    report["drafted_rules"] = _draft(report, model_call=model, generate=_generate(),
                                     scan=_scan({"base": [], "candidate": [_match(1)]}))
    assert len(model.calls) == 1

    store = RegressionStore(tmp_path / "r.sqlite")
    check = store.create("pizza", report["base_revision_id"], report["candidate_revision_id"])
    report["check_id"] = check["check_id"]
    store.save("pizza", check["check_id"], state="done", report=report)

    def forbidden(*_a, **_k):
        raise AssertionError("a gate read must not draft rules again")

    monkeypatch.setattr(drafted_rules, "draft_rules", forbidden)

    class Releases:
        def acceptance(self, *a, **k):
            return None

        carried = acceptance

    reads = [evaluate(store.get("pizza", check["check_id"]), store=Releases(), now=NOW) for _ in range(2)]
    assert [f["finding_id"] for f in reads[0]["findings"]] == [f["finding_id"] for f in reads[1]["findings"]]
    stored = store.get("pizza", check["check_id"])["report"]["drafted_rules"]["rules"][0]
    assert stored["yaml"] and stored["request"] and stored["model"] == "gpt-test"  # an operator can read what was accepted
    assert len(model.calls) == 1
