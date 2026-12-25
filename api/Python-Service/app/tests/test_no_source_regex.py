"""Guard: no module under app/code_quality/, app/static_rules/ or app/agent/plugins/,
and not the front-end checks and reports of app/projects/ui_source/, reads source text with regexes.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rule 1 and Constraints & Invariants.
Every module there that imports ``re`` must be listed below with its reason. ``text-evidence``
modules read configuration, manifests, CI, documentation or templates as data; ``validation``
modules check identifiers, paths, model output or tool logs. ``retiring`` modules still apply
regexes to source text and name the plan task that removes them; each task deletes its entries.
Plan: @.archcore/code-quality/implement-language-fact-producers.plan.md.
"""
from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
ROOTS = ("code_quality", "static_rules", "agent/plugins",
         "projects/ui_source/frontend_checks.py", "projects/ui_source/frontend_reports.py")
STATUSES = ("text-evidence", "validation", "retiring")

ALLOWED: dict[str, tuple[str, str]] = {
    # -- text evidence ------------------------------------------------------------------------
    "agent/plugins/frameworks/composer_roles.py": ("text-evidence", "PHPUnit XML configuration"),
    "agent/plugins/frameworks/laravel/localization.py": ("text-evidence", "translation catalogue paths"),
    "agent/plugins/frameworks/laravel/packages.py": ("text-evidence", "composer.json and composer.lock"),
    "agent/plugins/frameworks/laravel/probe_hints.py": ("text-evidence", "file names"),
    "agent/plugins/frameworks/symfony/code_roles.py": ("text-evidence", "doctrine_migrations YAML"),
    "agent/plugins/frameworks/symfony/localization.py": ("text-evidence", "catalogue and template paths"),
    "agent/plugins/languages/php/testing.py": ("text-evidence", "phpunit.xml, composer.lock versions and route-like literal values"),
    "agent/plugins/languages/php/packages.py": ("text-evidence", "composer.lock URLs and tags"),
    "agent/plugins/languages/typescript/packages.py": ("text-evidence", "yarn.lock entries and pnpm-lock.yaml versions"),
    "code_quality/accessibility_checks.py": ("text-evidence", "HTML templates"),
    "code_quality/documentation_checks.py": ("text-evidence", "Markdown and documentation"),
    "code_quality/evidence_checks.py": ("text-evidence", "Dockerfiles, CI definitions and image tags"),
    "code_quality/process_checks.py": ("text-evidence", "CI, Dockerfiles and composer scripts"),
    "projects/ui_source/frontend_reports.py": ("text-evidence", "tsc output and report XML"),
    "code_quality/localization_checks.py": ("text-evidence", "translation catalogues and template markup (code removed, never read)"),
    "code_quality/rule_search.py": ("text-evidence", "rule documentation Markdown"),
    # -- validation ---------------------------------------------------------------------------
    "agent/plugins/frameworks/laravel/schema_visualization.py": ("validation", "snake_case table names"),
    "code_quality/ai_suggestions.py": ("validation", "model output fences"),
    "code_quality/business_rules.py": ("validation", "rule identifiers"),
    "code_quality/external_analyzers.py": ("validation", "analyzer keys and tool logs"),
    "code_quality/false_positives.py": ("validation", "rule identifiers"),
    "code_quality/history_secrets.py": ("validation", "scanner rule names and dates"),
    "code_quality/http.py": ("validation", "request identifiers"),
    "code_quality/live_performance.py": ("validation", "route placeholders and finding rule names"),
    "code_quality/live_auth.py": ("validation", "login field names and login response text"),
    "code_quality/live_active.py": ("validation", "login route paths"),
    "code_quality/live_scanner.py": ("validation", "route placeholders, scanner alert CWEs and route matching"),
    "code_quality/live_browser.py": ("validation", "front-end route placeholders"),
    "code_quality/live_checks.py": ("validation", "live target responses: headers, error bodies and leaked-file signatures"),
    "code_quality/performance.py": ("validation", "route placeholders, field and header names"),
    "code_quality/route_authorization.py": ("validation", "route path placeholders"),
    "code_quality/rule_assist.py": ("validation", "model output fences"),
    "code_quality/rule_code.py": ("validation", "test file paths"),
    "code_quality/rule_index.py": ("validation", "document identifiers"),
    "static_rules/engine.py": ("validation", "Semgrep output and test file names"),
    "static_rules/rules.py": ("validation", "rule and project identifiers"),
    "code_quality/scip_index.py": ("validation", "SCIP symbol strings"),
    "code_quality/service.py": ("validation", "model output fences"),
    "code_quality/taint_analysis.py": ("validation", "taint stub file names"),
    # -- legacy test bootstrapper (@.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md) ----
    "agent/plugins/frameworks/django/routes.py": ("validation", "URL pattern strings from ast facts to path templates"),
    "agent/plugins/frameworks/fastapi/routes.py": ("validation", "path converters in route strings from ast facts"),
    "agent/plugins/frameworks/flask/routes.py": ("validation", "URL rule converters in route strings from ast facts"),
    "agent/plugins/frameworks/frontend/plugin.py": ("validation", "UI map route paths to page templates"),
    "agent/plugins/frameworks/nextjs/routes.py": ("validation", "file paths of app/ and pages/api routes"),
    "agent/plugins/frameworks/symfony/probe_hints.py": ("validation", "fixture and factory file names"),
    "agent/plugins/languages/javascript/testing.py": ("validation", "test file paths and URL strings from Tree-sitter facts"),
    "agent/plugins/languages/javascript/web.py": ("validation", "route strings, port values and env names from Tree-sitter facts"),
    "agent/plugins/languages/python/packages.py": ("text-evidence", "requirements pins and lockfile names"),
    "agent/plugins/languages/python/testing.py": ("validation", "URL strings from ast facts"),
    "agent/plugins/languages/python/web.py": ("text-evidence", "requirement specs, manifest file names and .env example keys"),
    # -- retiring: still regex over source text ------------------------------------------------
    "projects/ui_source/frontend_checks.py": ("retiring", "task 29: in-house rules with no bundled ESLint equivalent yet"),
}


def _imports_re(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(alias.name in ("re", "regex") for alias in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.module in ("re", "regex"):
            return True
    return False


def _modules_using_re() -> set[str]:
    found = set()
    for root in ROOTS:
        for path in [APP / root] if root.endswith(".py") else (APP / root).rglob("*.py"):
            if "__pycache__" not in path.parts and _imports_re(path):
                found.add(path.relative_to(APP).as_posix())
    return found


def test_every_regex_module_is_listed_with_a_reason():
    unlisted = sorted(_modules_using_re() - set(ALLOWED))
    assert not unlisted, (
        "These modules import re but are not in ALLOWED. Source text must be read through a "
        f"producer or the symbol graph (spec rule 1): {unlisted}")


def test_allowlist_has_no_stale_entries():
    stale = sorted(set(ALLOWED) - _modules_using_re())
    assert not stale, f"These modules no longer import re; remove them from ALLOWED: {stale}"


def test_entries_name_a_status_and_reason():
    for module, (status, reason) in ALLOWED.items():
        assert status in STATUSES, module
        assert reason.strip(), module
        if status == "retiring":
            assert reason.startswith("task"), f"{module} must name the plan task that retires it"
