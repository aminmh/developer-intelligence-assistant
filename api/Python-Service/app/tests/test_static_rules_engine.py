"""Shared static-rule engine: wider rule syntax, scopes, rule tests, autofix and fingerprints.

The engine tests run the real pinned Semgrep and are skipped where it is not installed.
"""
import io
import shutil
import zipfile

import pytest

from static_rules.rules import CustomRuleStore, validate_rule_yaml
from inspection.source_inventory import AssessmentError
from static_rules.engine import _suppressed, default_engine, match_fingerprint

needs_semgrep = pytest.mark.skipif(shutil.which("semgrep") is None, reason="Semgrep is not installed here")

TAINT = """rules:
  - id: input-to-shell
    mode: taint
    message: User input reaches a shell command.
    severity: ERROR
    languages: [python]
    pattern-sources:
      - pattern: input(...)
    pattern-sinks:
      - pattern: os.system(...)
    pattern-sanitizers:
      - pattern: shlex.quote(...)
    metadata:
      category: security
      cwe: ["CWE-78"]
"""

FIX = """rules:
  - id: compare-none-with-is
    message: Compare with None using is.
    severity: WARNING
    languages: [python]
    patterns:
      - pattern: $X == None
      - metavariable-regex:
          metavariable: $X
          regex: ^[a-z_]+$
    fix: $X is None
    paths:
      exclude: ["migrations/"]
    options:
      symbolic_propagation: true
    metadata:
      category: clean_code
"""

SOURCE = """import os
import shlex


def run():
    value = input()
    os.system(value)
    os.system(shlex.quote(value))
    if value == None:
        pass
    if value == None:  # nosemgrep: compare-none-with-is
        pass
"""


def _archive(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


@pytest.mark.parametrize("document", [TAINT, FIX])
def test_validator_accepts_taint_fix_paths_and_options(document):
    assert validate_rule_yaml(document)


@pytest.mark.parametrize("document, message", [
    (TAINT.replace("    pattern-sinks:\n      - pattern: os.system(...)\n", ""), "pattern-sinks"),
    (TAINT.replace("    mode: taint\n", ""), "exactly one of"),
    (FIX.replace("symbolic_propagation: true", "interfile: true"), "unsupported engine switches"),
    (FIX.replace('exclude: ["migrations/"]', 'exclude: ["../etc"]'), "invalid glob"),
    (FIX.replace("    fix: $X is None\n", "    fix: $X is None\n    fix-regex: {regex: a, replacement: b}\n"), "not both"),
    (FIX.replace("      - pattern: $X == None\n", "      - pattern: $X == None\n      - join: {}\n"), "join"),
    (FIX.replace("    paths:", "    r2c-internal-project-depends-on: {}\n    paths:"), "unsupported fields"),
])
def test_validator_rejects_unsafe_or_malformed_rules(document, message):
    with pytest.raises(AssessmentError, match=message):
        validate_rule_yaml(document)


def test_project_packs_are_shared_and_user_packs_stay_private(tmp_path):
    store = CustomRuleStore(tmp_path / "rules.db")
    mine = store.save("user-a", "Mine", FIX)
    shared = store.save("user-a", "Team", TAINT, scope="project", project_id="pizza",
                        tests={"cases.py": "# ruleid: input-to-shell\n"})

    assert mine["scope"] == "user" and shared["scope"] == "project"
    assert [item["rule_id"] for item in store.list("user-b", "pizza")] == [shared["rule_id"]]
    assert store.list("user-b", "other") == []
    assert {item["rule_id"] for item in store.enabled("user-b", "pizza")} == {shared["rule_id"]}
    assert {item["rule_id"] for item in store.enabled("user-a", "pizza")} == {mine["rule_id"], shared["rule_id"]}
    assert store.get("user-b", mine["rule_id"]) is None
    # Editing without a scope keeps the pack where it is and keeps its tests.
    edited = store.save("user-b", "Team v2", TAINT, shared["rule_id"])
    assert edited["scope"] == "project" and edited["tests"] == {"cases.py": "# ruleid: input-to-shell\n"}


def test_store_migrates_packs_created_before_scopes(tmp_path):
    import sqlite3

    path = tmp_path / "rules.db"
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE code_quality_custom_rules (rule_id TEXT PRIMARY KEY, user_key TEXT NOT NULL,
            title TEXT NOT NULL, yaml_text TEXT NOT NULL, enabled INTEGER NOT NULL, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL)""")
        db.execute("INSERT INTO code_quality_custom_rules VALUES('cqr_old', ?, 'Old', ?, 1, 'x', 'x')",
                   (CustomRuleStore._user_key("user-a"), FIX))

    rule = CustomRuleStore(path).get("user-a", "cqr_old")

    assert rule["scope"] == "user" and rule["tests"] == {} and rule["project_id"] is None


def test_test_file_names_are_checked(tmp_path):
    with pytest.raises(AssessmentError, match="Test file names"):
        CustomRuleStore(tmp_path / "rules.db").save("u", "T", FIX, tests={"../evil.py": "x"})


def test_nosemgrep_comment_suppresses_named_or_all_rules():
    lines = ["x == None  # nosemgrep: compare-none-with-is", "y == None  # nosemgrep", "z == None  # nosemgrep: other"]
    assert _suppressed(lines, 1, "compare-none-with-is")
    assert _suppressed(lines, 2, "anything")
    assert not _suppressed(lines, 3, "compare-none-with-is")


def test_fingerprint_ignores_location_and_whitespace():
    assert match_fingerprint("r", "os.system( value )") == match_fingerprint("r", "os.system(\n value\n)")
    assert match_fingerprint("r", "a") != match_fingerprint("s", "a")


@needs_semgrep
def test_scan_reports_taint_autofix_and_suppression():
    rules = TAINT + FIX.split("rules:\n", 1)[1]
    result = default_engine().scan(_archive({"app/run.py": SOURCE, "vendor/x.py": SOURCE,
                                             ".semgrepignore": "vendor/\n"}),
                                   ["app/run.py", "vendor/x.py"], rules, autofix=True, sarif=True)

    by_rule = {}
    for finding in result["findings"]:
        by_rule.setdefault(finding["rule"], []).append(finding)
    assert [item["line"] for item in by_rule["input-to-shell"]] == [7]  # the sanitized call is not reported
    assert [item["line"] for item in by_rule["compare-none-with-is"]] == [9]
    assert "+    if (value is None):" in by_rule["compare-none-with-is"][0]["fix_diff"]
    assert result["suppressed"] == 1
    assert all(item["path"] == "app/run.py" for item in result["findings"])  # .semgrepignore honoured
    assert result["sarif"] and '"version"' in result["sarif"]


@needs_semgrep
def test_rule_tests_pass_and_report_missed_lines():
    passing = "import os\ndef f():\n    v = input()\n    # ruleid: input-to-shell\n    os.system(v)\n    # ok: input-to-shell\n    os.system('ls')\n"
    engine = default_engine()

    assert engine.test(TAINT, {"cases.py": passing})["passed"] is True
    failing = engine.test(TAINT, {"cases.py": passing.replace("# ok:", "# ruleid:")})
    assert failing["passed"] is False
    assert failing["rules"]["input-to-shell"]["files"][0]["missed_lines"] == [7]


@needs_semgrep
def test_a_pattern_that_does_not_parse_is_rejected_not_reported_as_an_outage(tmp_path):
    from static_rules.engine import RuleRejected

    (tmp_path / "a.php").write_text("<?php\nclass A { public function __construct($a, $b) {} }\n", encoding="utf-8")
    rule = ("rules:\n- id: agent-search\n  message: m\n  severity: INFO\n  languages: [php]\n"
            "  pattern: public function __construct($$$)\n  metadata: {category: maintainability}\n")

    with pytest.raises(RuleRejected, match="could not parse"):
        default_engine().scan_directory(tmp_path, rule, lambda _path: True)
