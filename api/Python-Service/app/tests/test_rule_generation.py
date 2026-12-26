"""AI rule generation: drafts are validated and tested, failures go back to the model to repair."""
import json
import shutil

import pytest

from static_rules.rule_generation import MAX_ATTEMPTS, RuleGenerationError, generate_rule
from inspection.source_inventory import AssessmentError

pytestmark = pytest.mark.skipif(shutil.which("semgrep") is None, reason="Semgrep is not installed here")

RULE = """rules:
  - id: eq-none
    message: Compare with None using is.
    severity: WARNING
    languages: [python]
    pattern: $X == None
    metadata:
      category: clean_code
"""
GOOD_TESTS = {"cases.py": "# ruleid: eq-none\nif a == None: pass\n# ok: eq-none\nif a is None: pass\n"}
BAD_TESTS = {"cases.py": "# ruleid: eq-none\nif a is None: pass\n"}


def _model(*drafts):
    calls = []

    def call(prompt, **kwargs):
        calls.append(json.loads(prompt))
        draft = drafts[min(len(calls), len(drafts)) - 1]
        return (draft if isinstance(draft, str) else json.dumps(draft)), "test-model", "remote"

    return call, calls


def test_passing_draft_is_returned_after_one_attempt():
    call, calls = _model({"title": "None checks", "rules_yaml": RULE, "tests": GOOD_TESTS, "explanation": "x"})

    draft = generate_rule("Flag == None comparisons", languages=["python"], model_call=call)

    assert draft["passed"] is True and draft["attempts"] == 1 and draft["yaml"] == RULE
    assert calls[0][0]["content"]["request"] == "Flag == None comparisons"


def test_failing_tests_are_sent_back_and_repaired():
    call, calls = _model({"title": "t", "rules_yaml": RULE, "tests": BAD_TESTS},
                         {"title": "t", "rules_yaml": RULE, "tests": GOOD_TESTS})

    draft = generate_rule("Flag == None comparisons", model_call=call)

    assert draft["passed"] is True and draft["attempts"] == 2
    assert "did not match expected line" in calls[1][-1]["content"]


def test_invalid_format_is_repaired_and_unrepaired_draft_is_returned_with_the_problem():
    bad = RULE.replace("    pattern:", "    join: {}\n    pattern:")
    call, calls = _model({"title": "t", "rules_yaml": bad, "tests": GOOD_TESTS})

    draft = generate_rule("anything", model_call=call)

    assert draft["passed"] is False and draft["attempts"] == MAX_ATTEMPTS
    assert "rule format check failed" in draft["problem"]
    assert len(calls) == MAX_ATTEMPTS


def test_non_json_reply_and_model_errors_raise_generation_errors():
    call, _ = _model("not json")
    with pytest.raises(RuleGenerationError, match="did not return a rule draft"):
        generate_rule("x", model_call=call)

    def down(*_args, **_kwargs):
        raise ConnectionError("boom")

    with pytest.raises(RuleGenerationError, match="unavailable"):
        generate_rule("x", model_call=down)


@pytest.mark.parametrize("kwargs", [{"languages": ["cobol"]}, {"category": "style"}, {"example": "x" * 9000}])
def test_inputs_are_checked(kwargs):
    with pytest.raises(AssessmentError):
        generate_rule("x", model_call=lambda *a, **k: None, **kwargs)
