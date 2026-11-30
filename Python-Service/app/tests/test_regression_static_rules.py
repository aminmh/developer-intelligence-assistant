"""Regression diff scan: introduced / fixed / unchanged Semgrep findings and version-gated rules."""
import io
import shutil
import zipfile
from types import SimpleNamespace

import pytest

from code_quality.analyzers import _rule_document
from code_quality.rules import framework_gate_matches, validate_rule_yaml
from code_quality.service import AssessmentError
from regression.static_rules_diff import diff_findings


def _finding(fp, file="a.py", line=1, severity="WARNING", rule="r"):
    return {"fingerprint": fp, "file": file, "line": line, "severity": severity, "rule": rule,
            "category": "security", "message": "m"}


def test_moved_code_is_unchanged_and_only_new_matches_are_introduced():
    base = [_finding("x", line=10), _finding("y"), _finding("gone")]
    candidate = [_finding("x", file="b.py", line=40), _finding("y"), _finding("y", line=7), _finding("new", severity="ERROR")]

    result = diff_findings(base, candidate)

    assert result["counts"] == {"introduced": 2, "fixed": 1, "unchanged": 2}
    assert result["blocking"] == 1
    assert result["introduced"][0]["severity"] == "ERROR"  # most severe first
    assert [row["line"] for row in result["fixed"]] == [1]


GATED = """rules:
  - id: removed-dates-property
    message: Laravel 10 removed the $dates property; use $casts.
    severity: WARNING
    languages: [php]
    pattern: protected $dates = $X;
    metadata:
      category: reliability
      framework-versions: {"laravel/framework": ">=10"}
"""


def test_version_gate_runs_rules_only_on_matching_revisions():
    rule = validate_rule_yaml(GATED)[0]

    assert framework_gate_matches(rule, {"laravel/framework": "v10.48.4"})
    assert not framework_gate_matches(rule, {"laravel/framework": "9.52.0"})
    assert not framework_gate_matches(rule, {})
    assert not framework_gate_matches(rule, None)
    pack = [{"rule_id": "cqr_x", "content_hash": "h", "title": "Upgrade", "yaml": GATED}]
    assert "removed-dates" not in _rule_document(pack, False, {"laravel/framework": "9.0.0"})[0]
    assert "custom-cqr_x-0" in _rule_document(pack, False, {"laravel/framework": "10.1.0"})[0]


def test_invalid_version_range_is_rejected():
    with pytest.raises(AssessmentError, match="version range"):
        validate_rule_yaml(GATED.replace(">=10", "newer than ten"))


@pytest.mark.skipif(shutil.which("semgrep") is None, reason="Semgrep is not installed here")
def test_rule_changes_scans_both_revisions(monkeypatch, tmp_path):
    import code_quality.rules as rules_module
    import code_quality.service as service
    from regression.static_rules_diff import rule_changes

    monkeypatch.setattr(rules_module, "_store_path", lambda: tmp_path / "rules.db")
    monkeypatch.setattr(service.ReportStore, "exclusions", lambda self, project_id: [])
    rules_module.CustomRuleStore().save("dev", "Shell", """rules:
  - id: input-to-shell
    mode: taint
    message: input reaches os.system
    severity: ERROR
    languages: [python]
    pattern-sources: [{pattern: input()}]
    pattern-sinks: [{pattern: os.system(...)}]
    metadata: {category: security}
""", scope="project", project_id="pizza")

    def revision(source):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("app/run.py", source)
        return SimpleNamespace(archive_loader=lambda data=buffer.getvalue(): data)

    base = revision("import os\n\ndef run():\n    os.system('ls')\n")
    candidate = revision("import os\n\n\n\ndef run():\n    os.system('ls')\n    os.system(input())\n")

    result = rule_changes("pizza", base, candidate, "someone")

    assert result["state"] == "done", result
    # The taint rule (ERROR) and the built-in shell regex both flag only the new call on line 7;
    # the unchanged call moved from line 4 to line 6 and is not reported.
    assert result["counts"]["introduced"] == 2 and result["blocking"] == 1
    assert {row["line"] for row in result["introduced"]} == {7}
