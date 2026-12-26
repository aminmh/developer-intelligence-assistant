"""Custom Semgrep rule packs (per user or per project) with a validated YAML surface and tests."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import sqlite3
from typing import Any
from uuid import uuid4

import yaml

from data_admin.paths import code_quality_store
from inspection.source_inventory import AssessmentError
from static_rules.categories import CATEGORIES

MAX_RULE_BYTES = 16_000
MAX_RULES_PER_DOCUMENT = 20
MAX_RULES_PER_USER = 100
MAX_ACTIVE_RULE_BYTES = 128_000
MAX_RULE_BODY_BYTES = 6_000
SEARCH_KEYS = ("pattern", "patterns", "pattern-either", "pattern-regex")
TAINT_KEYS = ("pattern-sources", "pattern-sinks", "pattern-sanitizers", "pattern-propagators")
EXTRACT_KEYS = ("dest-language", "extract", "reduce", "transform", "dest-rules")
ALLOWED_KEYS = {"id", "message", "severity", "languages", "metadata", "mode", "fix", "fix-regex",
                "paths", "options", "min-version", "max-version", *SEARCH_KEYS, *TAINT_KEYS, *EXTRACT_KEYS}
ALLOWED_METADATA = {"category", "confidence", "technology", "cwe", "owasp", "references", "likelihood",
                    "impact", "subcategory", "description", "framework-versions"}
# Engine options a rule may set. Everything else (for example interfile or Pro switches) is refused.
ALLOWED_OPTIONS = {
    "constant_propagation", "symbolic_propagation", "taint_assume_safe_functions",
    "taint_assume_safe_indexes", "taint_assume_safe_numbers", "taint_assume_safe_booleans",
    "taint_only_propagate_through_assignments", "taint_unify_mvars", "taint_focus_on",
    "generic_engine", "generic_ellipsis_max_span", "generic_comment_style", "ac_matching",
    "commutative_boolop", "vardef_assign", "attr_expr", "implicit_return", "xml_attrs_implicit_ellipsis",
}
# Keys refused at any depth: experimental join mode, internal switches, supply-chain matching.
FORBIDDEN_KEYS = {"join", "r2c-internal-project-depends-on", "project-depends-on", "dependency"}
RULE_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}$")
SUPPORTED_SEMGREP_LANGUAGES = {
    "python", "javascript", "typescript", "php", "java", "kotlin", "go", "rust", "ruby",
    "csharp", "c", "cpp", "swift", "scala", "bash", "sql", "html", "css", "vue", "svelte",
    "dart", "elixir", "lua", "r", "pl", "erlang", "clojure", "terraform", "generic",
    "regex", "json", "yaml", "dockerfile", "hcl", "solidity", "ocaml", "julia", "jsonnet", "apex",
}
SEVERITIES = {"INFO", "WARNING", "ERROR", "LOW", "MEDIUM", "HIGH", "CRITICAL"}


def _forbidden_key(value: Any, depth: int = 0) -> str | None:
    if depth > 40:
        return "nesting"
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                return str(key)
            if key in FORBIDDEN_KEYS or key.startswith("r2c-internal"):
                return key
            found = _forbidden_key(child, depth + 1)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _forbidden_key(child, depth + 1)
            if found:
                return found
    return None


def _check_framework_versions(index: int, gates: Any) -> None:
    """``metadata.framework-versions`` maps an installed package to a version range, e.g.
    ``{"laravel/framework": ">=10,<11"}``; the rule runs only on revisions where it matches."""
    from packaging.specifiers import InvalidSpecifier, SpecifierSet

    if not isinstance(gates, dict) or not 1 <= len(gates) <= 5:
        raise AssessmentError(f"Rule {index} metadata.framework-versions must map 1 to 5 package names to version ranges.")
    for package, spec in gates.items():
        if not isinstance(package, str) or not 1 <= len(package) <= 120 or not isinstance(spec, str):
            raise AssessmentError(f"Rule {index} metadata.framework-versions needs package names and version ranges.")
        try:
            SpecifierSet(spec)
        except InvalidSpecifier as exc:
            raise AssessmentError(f"Rule {index} version range {spec!r} is invalid; use forms like >=10,<11.") from exc


def framework_gate_matches(rule: dict[str, Any], installed: dict[str, str] | None) -> bool:
    """True when a rule has no version gate, or every gated package is installed in a matching version."""
    from packaging.specifiers import SpecifierSet
    from packaging.version import InvalidVersion, Version

    gates = (rule.get("metadata") or {}).get("framework-versions") if isinstance(rule.get("metadata"), dict) else None
    if not gates:
        return True
    if not installed:
        return False
    for package, spec in gates.items():
        version = installed.get(str(package).lower())
        if not version:
            return False
        try:
            if Version(version.lstrip("vV").split("+")[0]) not in SpecifierSet(spec):
                return False
        except InvalidVersion:
            return False
    return True


def _check_paths(index: int, paths: Any) -> None:
    if not isinstance(paths, dict) or set(paths) - {"include", "exclude"}:
        raise AssessmentError(f"Rule {index} paths may only contain include and exclude lists.")
    for patterns in paths.values():
        if not isinstance(patterns, list) or len(patterns) > 50:
            raise AssessmentError(f"Rule {index} paths include/exclude must be lists of at most 50 globs.")
        for pattern in patterns:
            if not isinstance(pattern, str) or not pattern or len(pattern) > 200 or ".." in pattern.split("/"):
                raise AssessmentError(f"Rule {index} paths contain an invalid glob.")


def _check_mode(index: int, rule: dict[str, Any], mode: str) -> None:
    present = {key for key in (*SEARCH_KEYS, *TAINT_KEYS, *EXTRACT_KEYS) if key in rule}
    if mode == "search":
        search = [key for key in SEARCH_KEYS if key in rule]
        if len(search) != 1 or present - set(SEARCH_KEYS):
            raise AssessmentError(f"Rule {index} must use exactly one of pattern, patterns, pattern-either, or pattern-regex.")
        value = rule[search[0]]
        if search[0] in {"pattern", "pattern-regex"} and not isinstance(value, str):
            raise AssessmentError(f"Rule {index} pattern must be a string.")
        if search[0] in {"patterns", "pattern-either"} and not isinstance(value, list):
            raise AssessmentError(f"Rule {index} patterns must be a YAML list.")
    elif mode == "taint":
        if present - set(TAINT_KEYS):
            raise AssessmentError(f"Rule {index} uses taint mode; use pattern-sources and pattern-sinks instead of search patterns.")
        for key in ("pattern-sources", "pattern-sinks"):
            if not isinstance(rule.get(key), list) or not rule[key]:
                raise AssessmentError(f"Rule {index} taint mode needs a non-empty {key} list.")
        for key in ("pattern-sanitizers", "pattern-propagators"):
            if key in rule and not isinstance(rule[key], list):
                raise AssessmentError(f"Rule {index} {key} must be a YAML list.")
    elif mode == "extract":
        if present - set(EXTRACT_KEYS) - set(SEARCH_KEYS):
            raise AssessmentError(f"Rule {index} uses extract mode; taint keys are not allowed.")
        if not isinstance(rule.get("dest-language"), str) or rule["dest-language"] not in SUPPORTED_SEMGREP_LANGUAGES:
            raise AssessmentError(f"Rule {index} extract mode needs a supported dest-language.")
        if not isinstance(rule.get("extract"), str) or len([k for k in SEARCH_KEYS if k in rule]) != 1:
            raise AssessmentError(f"Rule {index} extract mode needs one search pattern and an extract metavariable.")
    else:
        raise AssessmentError(f"Rule {index} mode must be search, taint, or extract.")


def validate_rule_yaml(document: Any) -> list[dict[str, Any]]:
    """Validate the app's Semgrep rule subset before the engine sees it.

    Supported: search mode (pattern operators, metavariable-pattern/-regex/-comparison/
    -analysis/-type, focus-metavariable), taint mode (sources, sinks, sanitizers, propagators,
    labels, by-side-effect), extract mode, fix / fix-regex, paths and an allowlisted subset of
    options. Refused: join mode, internal switches, supply-chain keys and unknown fields.
    """
    if not isinstance(document, str) or not document.strip() or len(document.encode("utf-8")) > MAX_RULE_BYTES:
        raise AssessmentError("Enter a non-empty rule document under 16 KB.")
    try:
        data = yaml.safe_load(document)
    except yaml.YAMLError as exc:
        raise AssessmentError("Rule YAML is invalid. Check indentation and YAML syntax.") from exc
    if not isinstance(data, dict) or set(data) != {"rules"} or not isinstance(data["rules"], list):
        raise AssessmentError("Rule YAML must contain only a top-level rules list.")
    if not 1 <= len(data["rules"]) <= MAX_RULES_PER_DOCUMENT:
        raise AssessmentError("A rule document must contain between 1 and 20 rules.")
    validated = []
    seen_ids: set[str] = set()
    for index, rule in enumerate(data["rules"], start=1):
        if not isinstance(rule, dict):
            raise AssessmentError(f"Rule {index} must be a mapping.")
        unknown = set(rule) - ALLOWED_KEYS
        if unknown:
            raise AssessmentError(f"Rule {index} contains unsupported fields: {', '.join(sorted(map(str, unknown)))[:200]}.")
        forbidden = _forbidden_key(rule)
        if forbidden:
            raise AssessmentError(f"Rule {index} uses {forbidden}, which this app does not run.")
        rule_id = rule.get("id")
        if not isinstance(rule_id, str) or not RULE_ID.fullmatch(rule_id):
            raise AssessmentError(f"Rule {index} needs a short identifier using letters, numbers, dots, underscores, or hyphens.")
        if rule_id in seen_ids:
            raise AssessmentError(f"Rule identifier {rule_id} is duplicated in this rule set.")
        seen_ids.add(rule_id)
        mode = rule.get("mode", "search")
        languages = rule.get("languages")
        if not isinstance(languages, list) or not 1 <= len(languages) <= 20 or any(item not in SUPPORTED_SEMGREP_LANGUAGES for item in languages):
            raise AssessmentError(f"Rule {index} needs one or more supported Semgrep language names.")
        _check_mode(index, rule, mode)
        metadata = rule.get("metadata")
        if mode != "extract":
            if not isinstance(rule.get("message"), str) or not 1 <= len(rule["message"]) <= 500:
                raise AssessmentError(f"Rule {index} needs a message of at most 500 characters.")
            if rule.get("severity") not in SEVERITIES:
                raise AssessmentError(f"Rule {index} severity must be INFO, WARNING, or ERROR.")
            category = metadata.get("category") if isinstance(metadata, dict) else None
            if category not in CATEGORIES:
                raise AssessmentError(f"Rule {index} metadata.category must be one of: {', '.join(CATEGORIES)}.")
        if metadata is not None and (not isinstance(metadata, dict) or set(metadata) - ALLOWED_METADATA):
            raise AssessmentError(f"Rule {index} metadata may only contain: {', '.join(sorted(ALLOWED_METADATA))}.")
        if isinstance(metadata, dict) and "framework-versions" in metadata:
            _check_framework_versions(index, metadata["framework-versions"])
        if "paths" in rule:
            _check_paths(index, rule["paths"])
        if "options" in rule:
            options = rule["options"]
            if not isinstance(options, dict) or set(options) - ALLOWED_OPTIONS:
                raise AssessmentError(f"Rule {index} options contain unsupported engine switches.")
            if any(isinstance(value, (dict, list)) and key != "taint_assume_safe_functions" for key, value in options.items()):
                raise AssessmentError(f"Rule {index} option values must be plain values.")
        if "fix" in rule and (not isinstance(rule["fix"], str) or len(rule["fix"]) > 1_000):
            raise AssessmentError(f"Rule {index} fix must be a string of at most 1,000 characters.")
        if "fix-regex" in rule:
            fix_regex = rule["fix-regex"]
            if (not isinstance(fix_regex, dict) or set(fix_regex) - {"regex", "replacement", "count"}
                    or not isinstance(fix_regex.get("regex"), str) or not isinstance(fix_regex.get("replacement"), str)):
                raise AssessmentError(f"Rule {index} fix-regex needs regex and replacement strings.")
        if "fix" in rule and "fix-regex" in rule:
            raise AssessmentError(f"Rule {index} can use fix or fix-regex, not both.")
        try:
            body_bytes = len(json.dumps(rule, ensure_ascii=False, default=str).encode("utf-8"))
        except (TypeError, ValueError, RecursionError) as exc:
            raise AssessmentError(f"Rule {index} contains unsupported YAML values.") from exc
        if body_bytes > MAX_RULE_BODY_BYTES:
            raise AssessmentError(f"Rule {index} exceeds 6 KB.")
        validated.append(rule)
    return validated


SCOPES = {"user", "project"}
PROJECT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def validate_test_files(files: Any) -> dict[str, str]:
    from static_rules.engine import MAX_TEST_FILE_BYTES, MAX_TEST_FILES, TEST_FILE_NAME

    if files is None:
        return {}
    if not isinstance(files, dict) or len(files) > MAX_TEST_FILES:
        raise AssessmentError(f"Test files must be a mapping of at most {MAX_TEST_FILES} files.")
    for name, content in files.items():
        if not isinstance(name, str) or not TEST_FILE_NAME.fullmatch(name):
            raise AssessmentError("Test file names may use letters, numbers, - and _, then an extension, for example cases.py or cases.fixed.py.")
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_TEST_FILE_BYTES:
            raise AssessmentError(f"Test file {name} must be text under 64 KB.")
    return dict(files)


class CustomRuleStore:
    """Custom rule packs owned by one user, or shared by everyone working on one project.

    A user pack runs in that user's assessments of any project. A project pack runs in every
    assessment of its project, whoever starts it, and anyone with access may edit it.
    """

    def __init__(self, path=None):
        self.path = path or code_quality_store()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS code_quality_custom_rules (
                rule_id TEXT PRIMARY KEY, user_key TEXT NOT NULL, title TEXT NOT NULL,
                yaml_text TEXT NOT NULL, enabled INTEGER NOT NULL, created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL)""")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(code_quality_custom_rules)")}
            # Migration: packs created before scopes existed belong to their user.
            if "scope" not in columns:
                db.execute("ALTER TABLE code_quality_custom_rules ADD COLUMN scope TEXT NOT NULL DEFAULT 'user'")
            if "project_id" not in columns:
                db.execute("ALTER TABLE code_quality_custom_rules ADD COLUMN project_id TEXT")
            if "tests_json" not in columns:
                db.execute("ALTER TABLE code_quality_custom_rules ADD COLUMN tests_json TEXT NOT NULL DEFAULT '{}'")
            if "test_result_json" not in columns:
                db.execute("ALTER TABLE code_quality_custom_rules ADD COLUMN test_result_json TEXT")
            db.execute("CREATE INDEX IF NOT EXISTS code_quality_custom_rules_user ON code_quality_custom_rules(user_key, updated_at DESC)")
            db.execute("CREATE INDEX IF NOT EXISTS code_quality_custom_rules_project ON code_quality_custom_rules(project_id, scope)")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _user_key(user_id: str) -> str:
        return sha256(user_id.encode("utf-8")).hexdigest()

    def _public(self, row, user_key: str | None = None) -> dict[str, Any]:
        try:
            tests = json.loads(row["tests_json"] or "{}")
        except ValueError:
            tests = {}
        try:
            test_result = json.loads(row["test_result_json"]) if row["test_result_json"] else None
        except ValueError:
            test_result = None
        return {"rule_id": row["rule_id"], "title": row["title"], "yaml": row["yaml_text"],
                "enabled": bool(row["enabled"]), "created_at": row["created_at"],
                "updated_at": row["updated_at"], "scope": row["scope"], "project_id": row["project_id"],
                "owned": user_key is None or row["user_key"] == user_key,
                "tests": tests, "test_result": test_result,
                "content_hash": sha256(row["yaml_text"].encode()).hexdigest()}

    _ACCESS = "(user_key=? AND scope='user') OR scope='project'"

    def list(self, user_id: str, project_id: str | None = None) -> list[dict[str, Any]]:
        user_key = self._user_key(user_id)
        with self._connect() as db:
            if project_id:
                rows = db.execute("SELECT * FROM code_quality_custom_rules WHERE (user_key=? AND scope='user') "
                                  "OR (scope='project' AND project_id=?) ORDER BY scope DESC, updated_at DESC",
                                  (user_key, project_id)).fetchall()
            else:
                rows = db.execute("SELECT * FROM code_quality_custom_rules WHERE user_key=? AND scope='user' "
                                  "ORDER BY updated_at DESC", (user_key,)).fetchall()
        return [self._public(row, user_key) for row in rows]

    def get(self, user_id: str, rule_id: str) -> dict[str, Any] | None:
        user_key = self._user_key(user_id)
        with self._connect() as db:
            row = db.execute(f"SELECT * FROM code_quality_custom_rules WHERE rule_id=? AND ({self._ACCESS})",
                             (rule_id, user_key)).fetchone()
        return self._public(row, user_key) if row else None

    def save(self, user_id: str, title: Any, document: Any, rule_id: str | None = None,
             scope: Any = None, project_id: Any = None, tests: Any = None) -> dict[str, Any] | None:
        validate_rule_yaml(document)
        if scope is None:
            existing = self.get(user_id, rule_id) if rule_id else None
            scope = existing["scope"] if existing else "user"
            project_id = existing["project_id"] if existing and project_id is None else project_id
        test_files = validate_test_files(tests)
        title = title.strip() if isinstance(title, str) else ""
        if not 1 <= len(title) <= 100:
            raise AssessmentError("Rule set name must be between 1 and 100 characters.")
        if scope not in SCOPES:
            raise AssessmentError("Scope must be user or project.")
        if scope == "project" and (not isinstance(project_id, str) or not PROJECT_ID.fullmatch(project_id)):
            raise AssessmentError("A project rule set needs a project.")
        if scope == "user":
            project_id = None
        user_key = self._user_key(user_id)
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as db:
            if rule_id:
                assignments = "title=?,yaml_text=?,updated_at=?,scope=?,project_id=?,test_result_json=NULL"
                values: list[Any] = [title, document, now, scope, project_id]
                if tests is not None:
                    assignments += ",tests_json=?"
                    values.append(json.dumps(test_files))
                changed = db.execute(f"UPDATE code_quality_custom_rules SET {assignments} WHERE rule_id=? AND ({self._ACCESS})",
                                     (*values, rule_id, user_key)).rowcount
                if not changed:
                    return None
            else:
                count = db.execute("SELECT COUNT(*) FROM code_quality_custom_rules WHERE user_key=?", (user_key,)).fetchone()[0]
                if count >= MAX_RULES_PER_USER:
                    raise AssessmentError("You have reached the limit of 100 custom rule sets.")
                rule_id = "cqr_" + uuid4().hex
                db.execute("INSERT INTO code_quality_custom_rules (rule_id,user_key,title,yaml_text,enabled,created_at,"
                           "updated_at,scope,project_id,tests_json) VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (rule_id, user_key, title, document, 1, now, now, scope, project_id, json.dumps(test_files)))
        return self.get(user_id, rule_id)

    def record_test_result(self, user_id: str, rule_id: str, result: dict[str, Any]) -> None:
        with self._connect() as db:
            db.execute(f"UPDATE code_quality_custom_rules SET test_result_json=? WHERE rule_id=? AND ({self._ACCESS})",
                       (json.dumps(result)[:200_000], rule_id, self._user_key(user_id)))

    def set_enabled(self, user_id: str, rule_id: str, enabled: bool) -> dict[str, Any] | None:
        with self._connect() as db:
            changed = db.execute(f"UPDATE code_quality_custom_rules SET enabled=?,updated_at=? WHERE rule_id=? AND ({self._ACCESS})",
                (int(enabled), datetime.now(timezone.utc).isoformat(), rule_id, self._user_key(user_id))).rowcount
        return self.get(user_id, rule_id) if changed else None

    def delete(self, user_id: str, rule_id: str) -> bool:
        with self._connect() as db:
            return bool(db.execute(f"DELETE FROM code_quality_custom_rules WHERE rule_id=? AND ({self._ACCESS})",
                                   (rule_id, self._user_key(user_id))).rowcount)

    def enabled(self, user_id: str, project_id: str | None = None) -> list[dict[str, Any]]:
        """Packs one assessment runs: the user's enabled packs plus the project's enabled packs."""
        user_key = self._user_key(user_id)
        with self._connect() as db:
            rows = db.execute("SELECT * FROM code_quality_custom_rules WHERE enabled=1 AND ((user_key=? AND scope='user') "
                              "OR (scope='project' AND project_id=?)) ORDER BY scope, rule_id",
                              (user_key, project_id or "")).fetchall()
        results = [self._public(row, user_key) for row in rows]
        if sum(len(item["yaml"].encode("utf-8")) for item in results) > MAX_ACTIVE_RULE_BYTES:
            raise AssessmentError("Enabled custom rules exceed the 128 KB assessment limit. Disable or reduce some rules.")
        return results
