"""Chat agent Semgrep tools: search, explain, test, fix preview and approved save."""
import shutil

import pytest

import static_rules.rules as rules_module
import main  # noqa: F401 — registers the features' tools, as the running app does
from agent_tools.builtins import builtin_tools
from agent_tools.static_rules import STATIC_RULE_TOOLS
from agent_tools.types import EFFECT_READ_ONLY, EFFECT_SIDE_EFFECTING, ToolCallRejected, ToolContext
from agent_tools.validation import validate_input_schema

pytestmark = pytest.mark.skipif(shutil.which("semgrep") is None, reason="Semgrep is not installed here")
TOOLS = {tool.name: tool for tool in STATIC_RULE_TOOLS}

RULE = """rules:
  - id: no-eq-none
    message: Compare with None using is.
    severity: WARNING
    languages: [python]
    pattern: $X == None
    fix: $X is None
    metadata:
      category: clean_code
"""
TESTS = {"cases.py": "# ruleid: no-eq-none\nif a == None: pass\n# ok: no-eq-none\nif a is None: pass\n"}


@pytest.fixture
def context(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("import os\n\ndef run(a):\n    if a == None:\n        os.system(input())\n")
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "lib.py").write_text("if b == None: pass\n")
    (tmp_path / ".env").write_text("SECRET=1\n")
    return ToolContext(workflow="chat", workspace_path=str(tmp_path), project_id="pizza")


def test_tools_are_registered_with_valid_schemas_and_effects():
    names = {tool.name for tool in builtin_tools()}
    assert set(TOOLS) <= names
    for tool in STATIC_RULE_TOOLS:
        validate_input_schema(tool.input_schema)
        assert len(tool.description) <= 1024
    assert TOOLS["semgrep_save_rule"].effect == EFFECT_SIDE_EFFECTING
    assert all(tool.effect == EFFECT_READ_ONLY for name, tool in TOOLS.items() if name != "semgrep_save_rule")


def test_search_by_pattern_skips_dependency_directories(context):
    result = TOOLS["semgrep_search"].handler({"pattern": "$X == None", "language": "python"}, context)

    assert [(item["path"], item["line"]) for item in result["items"]] == [("app/main.py", 4)]


def test_search_with_taint_rule(context):
    taint = """rules:
  - id: input-to-shell
    mode: taint
    message: input reaches os.system
    severity: ERROR
    languages: [python]
    pattern-sources: [{pattern: input()}]
    pattern-sinks: [{pattern: os.system(...)}]
    metadata: {category: security}
"""
    result = TOOLS["semgrep_search"].handler({"rule_yaml": taint}, context)

    assert [item["line"] for item in result["items"]] == [5]


def test_fix_preview_returns_diffs_without_writing(context, tmp_path):
    result = TOOLS["semgrep_fix_preview"].handler({"rule_yaml": RULE}, context)

    assert "+    if (a is None):" in result["items"][0]["fix_diff"]
    assert "a == None" in (tmp_path / "app" / "main.py").read_text()


def test_explain_pattern_and_test_rule(context):
    explained = TOOLS["semgrep_explain_pattern"].handler({"language": "python", "pattern": "$X == None"}, context)
    assert "pattern_tree" in explained and explained["pattern_tree"].strip()

    assert TOOLS["semgrep_test_rule"].handler({"rule_yaml": RULE, "tests": TESTS}, context)["passed"] is True


def test_save_requires_passing_tests_and_stores_a_project_pack(context, tmp_path, monkeypatch):
    monkeypatch.setattr(rules_module, "code_quality_store", lambda: tmp_path / "rules.db")
    failing = {"cases.py": TESTS["cases.py"].replace("# ok:", "# ruleid:")}
    with pytest.raises(ToolCallRejected, match="tests fail"):
        TOOLS["semgrep_save_rule"].handler({"title": "None checks", "rule_yaml": RULE, "tests": failing}, context)

    saved = TOOLS["semgrep_save_rule"].handler({"title": "None checks", "rule_yaml": RULE, "tests": TESTS}, context)

    packs = rules_module.CustomRuleStore().enabled("someone-else", "pizza")
    assert [pack["rule_id"] for pack in packs] == [saved["rule_id"]]
    assert packs[0]["test_result"]["passed"] is True


def test_invalid_rule_is_rejected_before_running(context):
    with pytest.raises(ToolCallRejected, match="unsupported fields"):
        TOOLS["semgrep_search"].handler({"rule_yaml": RULE.replace("    fix:", "    join: {}\n    fix:")}, context)


def test_an_ast_grep_wildcard_is_refused_with_the_semgrep_spelling():
    import pytest

    from agent_tools.static_rules import _rule_from_args
    from agent_tools.types import ToolCallRejected

    with pytest.raises(ToolCallRejected) as raised:
        _rule_from_args({"language": "php", "pattern": "public function __construct($A, $B, $$$)"})
    assert "`...`" in raised.value.message and "code_structural_search" in raised.value.message
    # A regex may contain the characters, and a Semgrep ellipsis is fine.
    assert "pattern-regex" in _rule_from_args({"language": "php", "pattern": r"\$\$\$", "regex": True})
    assert "function __construct" in _rule_from_args({"language": "php", "pattern": "function __construct($A, ...) {...}"})
