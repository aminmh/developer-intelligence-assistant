"""Semgrep tools for the chat agent, backed by the shared static-rule engine.

The agent can search code with Semgrep patterns or full rules (taint mode included), see how
Semgrep parses a pattern, test a rule it drafted against annotated fixtures, preview autofix
diffs, and — only after the user approves — save a tested rule as a project rule pack that later
assessments and regression checks run. Rules must pass the same validator as the Checks editor.
"""

from __future__ import annotations

from typing import Any

import yaml

from agent_tools.types import (
    EFFECT_READ_ONLY, EFFECT_SIDE_EFFECTING, SOURCE_BUILTIN, USER_WORKFLOWS, ToolCallRejected, ToolContext,
    ToolDefinition,
)

AGENT_PACK_OWNER = "agent"
_MAX_RESULTS = {"type": "integer", "minimum": 1, "maximum": 200, "default": 40}
_PATH_GLOB = {"type": "string", "maxLength": 200, "description": "Optional glob to limit files, e.g. 'app/**/*.php'."}
_RULE_YAML = {"type": "string", "minLength": 10, "maxLength": 16000,
              "description": "A Semgrep rules document: a top-level `rules` list. Finding rules need "
                             "metadata.category (security, clean_code, maintainability, reliability, performance)."}
_TESTS = {"type": "object", "maxProperties": 10, "additionalProperties": {"type": "string", "maxLength": 16000},
          "description": "Test files by name, e.g. {\"cases.php\": \"...\"}. Mark lines that must match with "
                         "`// ruleid: <rule-id>` (in the language's comment syntax) and lines that must not with "
                         "`// ok: <rule-id>` on the line above. `cases.fixed.php` holds the expected autofix output."}
_LANGUAGES = sorted({
    "python", "javascript", "typescript", "php", "java", "kotlin", "go", "rust", "ruby", "csharp", "c", "cpp",
    "swift", "scala", "bash", "sql", "html", "vue", "dart", "elixir", "lua", "terraform", "json", "yaml",
    "dockerfile", "hcl", "solidity", "generic", "regex",
})


def _engine():
    from static_rules.engine import default_engine

    return default_engine()


def _validate(document: str) -> list[dict[str, Any]]:
    from static_rules.rules import validate_rule_yaml
    from inspection.source_inventory import AssessmentError

    try:
        return validate_rule_yaml(document)
    except AssessmentError as exc:
        raise ToolCallRejected("invalid_rule", str(exc)) from exc


def _call(fn, *args, **kwargs):
    from static_rules.engine import EngineUnavailable, RuleRejected

    try:
        return fn(*args, **kwargs)
    except RuleRejected as exc:
        raise ToolCallRejected("invalid_rule", str(exc)) from exc
    except EngineUnavailable as exc:
        raise ToolCallRejected("unavailable", str(exc)) from exc


def _rule_from_args(args: dict[str, Any]) -> str:
    if args.get("rule_yaml"):
        if args.get("pattern"):
            raise ToolCallRejected("invalid_arguments", "Pass either pattern or rule_yaml, not both.")
        return str(args["rule_yaml"])
    pattern, language = args.get("pattern"), args.get("language")
    if not pattern or not language:
        raise ToolCallRejected("invalid_arguments", "Pass pattern with language, or a full rule_yaml.")
    if "$$$" in str(pattern) and not args.get("regex"):
        raise ToolCallRejected(
            "invalid_arguments",
            "`$$$` is ast-grep syntax and is not valid in Semgrep. In a Semgrep pattern `...` matches any arguments or "
            "statements, so `function __construct($A, $B, $C, ...) {...}` matches constructors with at least three "
            "parameters. Retry with `...`, or use code_structural_search, where `$$$` is valid.")
    key = "pattern-regex" if args.get("regex") else "pattern"
    return yaml.safe_dump({"rules": [{
        "id": "agent-search", "message": "Pattern match", "severity": "INFO", "languages": [language],
        key: pattern, "metadata": {"category": "maintainability"}}]}, sort_keys=False)


def _scan(args: dict[str, Any], context: ToolContext, autofix: bool) -> dict[str, Any]:
    from agent_tools.source import resolve_source
    from infra.source_archive import EXCLUDED_SOURCE_DIRS

    document = _rule_from_args(args)
    _validate(document)
    root = resolve_source(context)
    limit = int(args.get("max_results", 40))
    result = _call(_engine().scan_directory, root.path, document, lambda path: not root.is_excluded(path),
                   include=args.get("path_glob") or None, exclude_dirs=sorted(EXCLUDED_SOURCE_DIRS),
                   autofix=autofix, max_results=limit if not autofix else min(limit, 50))
    items = []
    for finding in result["findings"]:
        item = {"path": finding["path"], "line": finding["line"], "end_line": finding["end_line"],
                "rule": finding["rule"], "severity": finding["severity"], "message": finding["message"][:200],
                "text": finding["snippet"][:300]}
        if autofix:
            if not finding.get("fix_diff"):
                continue
            item["fix_diff"] = finding["fix_diff"]
        items.append(item)
    items.sort(key=lambda row: (row["path"], row["line"]))
    return {"source": root.origin, "engine": f"semgrep {result['version']}", "items": items,
            "truncated": result["truncated"], "suppressed_by_nosemgrep": result["suppressed"],
            "errors": result.get("errors", [])}


def _search(args: dict[str, Any], context: ToolContext) -> dict[str, Any]:
    return _scan(args, context, autofix=False)


def _fix_preview(args: dict[str, Any], context: ToolContext) -> dict[str, Any]:
    rules = _validate(_rule_from_args(args))
    if not any("fix" in rule or "fix-regex" in rule for rule in rules):
        raise ToolCallRejected("invalid_rule", "Add fix or fix-regex to at least one rule to preview fixes.")
    result = _scan(args, context, autofix=True)
    result["note"] = "Diffs are a preview; nothing was written. Apply them through a refactor the user approves."
    return result


def _explain(args: dict[str, Any], _context: ToolContext) -> dict[str, Any]:
    language = str(args["language"])
    engine = _engine()
    output: dict[str, Any] = {"language": language}
    if args.get("pattern"):
        output["pattern_tree"] = _call(engine.dump, "pattern", language, str(args["pattern"]))
    if args.get("code"):
        output["code_tree"] = _call(engine.dump, "ast", language, str(args["code"]))
    if len(output) == 1:
        raise ToolCallRejected("invalid_arguments", "Pass a pattern, code, or both.")
    return output


def _test(args: dict[str, Any], _context: ToolContext) -> dict[str, Any]:
    from static_rules.rules import validate_test_files
    from inspection.source_inventory import AssessmentError

    document = str(args["rule_yaml"])
    _validate(document)
    try:
        files = validate_test_files(args.get("tests") or {})
    except AssessmentError as exc:
        raise ToolCallRejected("invalid_tests", str(exc)) from exc
    engine = _engine()
    _call(engine.validate, document)
    return _call(engine.test, document, files)


def _save(args: dict[str, Any], context: ToolContext) -> dict[str, Any]:
    """Save a tested rule set as a project pack. Side-effecting: the user approves each call."""
    from static_rules.rules import CustomRuleStore, validate_test_files
    from inspection.source_inventory import AssessmentError

    if not context.project_id:
        raise ToolCallRejected("unavailable", "Saving a rule set needs a project.")
    document = str(args["rule_yaml"])
    _validate(document)
    try:
        files = validate_test_files(args.get("tests") or {})
    except AssessmentError as exc:
        raise ToolCallRejected("invalid_tests", str(exc)) from exc
    if not files:
        raise ToolCallRejected("invalid_tests", "Save only rules with test cases; pass the tests you ran.")
    engine = _engine()
    _call(engine.validate, document)
    outcome = _call(engine.test, document, files)
    if not outcome["passed"]:
        raise ToolCallRejected("tests_failed", "The rule tests fail; fix the rule or tests and run semgrep_test_rule first.")
    store = CustomRuleStore()
    try:
        saved = store.save(AGENT_PACK_OWNER, args["title"], document, scope="project",
                           project_id=context.project_id, tests=files)
    except AssessmentError as exc:
        raise ToolCallRejected("invalid_rule", str(exc)) from exc
    store.record_test_result(AGENT_PACK_OWNER, saved["rule_id"], outcome)
    return {"saved": True, "rule_id": saved["rule_id"], "title": saved["title"], "scope": "project",
            "detail": "Saved as an enabled project rule set. It runs in later assessments and regression checks "
                      "of this project and can be edited under Code quality → Checks."}


def _definition(name: str, description: str, schema: dict[str, Any], handler, effect: str = EFFECT_READ_ONLY,
                timeout: int = 90) -> ToolDefinition:
    return ToolDefinition(name=name, description=description, input_schema=schema, effect=effect,
                          source=SOURCE_BUILTIN, workflows=USER_WORKFLOWS, handler=handler, timeout_seconds=timeout)


STATIC_RULE_TOOLS = [
    _definition(
        "semgrep_search",
        "Search the project with Semgrep, which understands code semantically across languages: `$X` binds one "
        "expression, `...` matches any arguments or statements, and equivalent forms match (aliases, constants, "
        "argument order with keywords). Pass a pattern with its language for a quick search, or a full rule_yaml "
        "for pattern-inside/-not, metavariable conditions or taint mode (pattern-sources/-sinks/-sanitizers, which "
        "follows data within one function). Prefer it over code_structural_search when meaning matters more than "
        "exact syntax. Use `...` (never `$$$`, which is ast-grep) for any arguments or statements, and give a method "
        "its body: `function __construct($A, $B, $C, ...) {...}` matches constructors with at least three parameters.",
        {"type": "object", "properties": {
            "pattern": {"type": "string", "minLength": 1, "maxLength": 2000},
            "language": {"type": "string", "enum": _LANGUAGES},
            "regex": {"type": "boolean", "default": False, "description": "Treat pattern as a regex (pattern-regex)."},
            "rule_yaml": _RULE_YAML, "path_glob": _PATH_GLOB, "max_results": _MAX_RESULTS},
         "additionalProperties": False},
        _search,
    ),
    _definition(
        "semgrep_explain_pattern",
        "Show how Semgrep parses a pattern and/or a code snippet in one language. Compare the two trees when a "
        "pattern does not match code that looks the same.",
        {"type": "object", "properties": {
            "language": {"type": "string", "enum": _LANGUAGES},
            "pattern": {"type": "string", "minLength": 1, "maxLength": 2000},
            "code": {"type": "string", "minLength": 1, "maxLength": 4000}},
         "required": ["language"], "additionalProperties": False},
        _explain, timeout=30,
    ),
    _definition(
        "semgrep_test_rule",
        "Run a drafted Semgrep rule against annotated test files (`semgrep --test`). Returns per rule whether it "
        "passed, which expected lines it missed and which lines it matched unexpectedly. Draft a rule, run this, "
        "and refine until it passes before showing or saving the rule.",
        {"type": "object", "properties": {"rule_yaml": _RULE_YAML, "tests": _TESTS},
         "required": ["rule_yaml", "tests"], "additionalProperties": False},
        _test, timeout=60,
    ),
    _definition(
        "semgrep_fix_preview",
        "Preview the autofix of Semgrep rules with fix or fix-regex across the project, as unified diffs. Nothing "
        "is written; use the diffs to propose a refactor the user approves.",
        {"type": "object", "properties": {"rule_yaml": _RULE_YAML, "path_glob": _PATH_GLOB, "max_results": _MAX_RESULTS},
         "required": ["rule_yaml"], "additionalProperties": False},
        _fix_preview,
    ),
    _definition(
        "semgrep_save_rule",
        "Save a Semgrep rule set whose tests pass as an enabled project rule pack, so every later assessment and "
        "regression check of this project runs it. The user must approve the call. Use it when the user asks to "
        "keep a check, for example upgrade checks drafted from a framework's upgrade guide.",
        {"type": "object", "properties": {
            "title": {"type": "string", "minLength": 1, "maxLength": 100}, "rule_yaml": _RULE_YAML, "tests": _TESTS},
         "required": ["title", "rule_yaml", "tests"], "additionalProperties": False},
        _save, effect=EFFECT_SIDE_EFFECTING, timeout=60,
    ),
]
