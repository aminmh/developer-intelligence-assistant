"""Guard: no module under app/code_quality/ or app/agent/plugins/ reads source text with regexes.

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
ROOTS = ("code_quality", "agent/plugins")
STATUSES = ("text-evidence", "validation", "retiring")

ALLOWED: dict[str, tuple[str, str]] = {
    # -- text evidence ------------------------------------------------------------------------
    "agent/plugins/frameworks/composer_roles.py": ("text-evidence", "PHPUnit XML configuration"),
    "agent/plugins/frameworks/laravel/localization.py": ("text-evidence", "translation catalogue paths"),
    "agent/plugins/frameworks/laravel/packages.py": ("text-evidence", "composer.json and composer.lock"),
    "agent/plugins/frameworks/laravel/probe_hints.py": ("text-evidence", "file names"),
    "agent/plugins/frameworks/symfony/code_roles.py": ("text-evidence", "doctrine_migrations YAML"),
    "agent/plugins/frameworks/symfony/localization.py": ("text-evidence", "catalogue and template paths"),
    "agent/plugins/languages/php/packages.py": ("text-evidence", "composer.lock URLs and tags"),
    "code_quality/accessibility_checks.py": ("text-evidence", "HTML templates"),
    "code_quality/documentation_checks.py": ("text-evidence", "Markdown and documentation"),
    "code_quality/evidence_checks.py": ("text-evidence", "Dockerfiles, CI definitions and image tags"),
    "code_quality/process_checks.py": ("text-evidence", "CI, Dockerfiles and composer scripts"),
    "code_quality/frontend_reports.py": ("text-evidence", "tsc output and report XML"),
    "code_quality/rule_search.py": ("text-evidence", "rule documentation Markdown"),
    # -- validation ---------------------------------------------------------------------------
    "agent/plugins/frameworks/laravel/schema_visualization.py": ("validation", "snake_case table names"),
    "code_quality/ai_suggestions.py": ("validation", "model output fences"),
    "code_quality/business_rules.py": ("validation", "rule identifiers"),
    "code_quality/external_analyzers.py": ("validation", "analyzer keys, certificate hashes and tool logs"),
    "code_quality/false_positives.py": ("validation", "rule identifiers"),
    "code_quality/history_secrets.py": ("validation", "commit hashes, dates and storage keys"),
    "code_quality/http.py": ("validation", "request identifiers"),
    "code_quality/performance.py": ("validation", "route placeholders, field and header names"),
    "code_quality/remote_worker.py": ("validation", "worker identifiers and result fields"),
    "code_quality/revision_deletion.py": ("validation", "collection and table names"),
    "code_quality/route_authorization.py": ("validation", "route path placeholders"),
    "code_quality/rule_assist.py": ("validation", "model output fences"),
    "code_quality/rule_code.py": ("validation", "diff hunks and paths"),
    "code_quality/rule_index.py": ("validation", "document identifiers"),
    "code_quality/rules.py": ("validation", "rule and project identifiers"),
    "code_quality/scip_index.py": ("validation", "SCIP symbol strings"),
    "code_quality/taint_analysis.py": ("validation", "taint stub file names"),
    # -- retiring: still regex over source text ------------------------------------------------
    "agent/plugins/frameworks/laravel/behaviors.py": ("retiring", "task 13: php-facts-4"),
    "agent/plugins/frameworks/laravel/config.py": ("retiring", "task 13: php-facts-4 returns"),
    "agent/plugins/frameworks/laravel/errors.py": ("retiring", "task 13: php-facts-4"),
    "agent/plugins/frameworks/laravel/frontend.py": ("retiring", "task 13: php-facts-4"),
    "agent/plugins/frameworks/laravel/models.py": ("retiring", "task 13: php-facts-4"),
    "agent/plugins/frameworks/laravel/plugin.py": ("retiring", "task 13: controller scan onto facts"),
    "agent/plugins/frameworks/laravel/routes.py": ("retiring", "task 12: routes_from_facts"),
    "agent/plugins/frameworks/laravel/schema.py": ("retiring", "task 13: php-facts-4"),
    "agent/plugins/frameworks/laravel/wiring.py": ("retiring", "task 13: php-facts-4"),
    "agent/plugins/frameworks/symfony/routes.py": ("retiring", "task 13: docblock annotation arguments"),
    "agent/plugins/languages/php/testing.py": ("retiring", "task 13: Pest calls from facts"),
    "code_quality/flow_tracing.py": ("retiring", "task 15: reachability_model records"),
    "code_quality/php_design.py": ("retiring", "task 14: chunk cyclomatic"),
    "code_quality/frontend_checks.py": ("retiring", "tasks 27-29: ESLint"),
    "code_quality/category_context.py": ("retiring", "task 33: excerpt hints from producer facts"),
    "code_quality/localization_checks.py": ("retiring", "task 33: _LOCALE_BLIND over source"),
    "code_quality/service.py": ("retiring", "task 33: high-branching from chunk metrics"),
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
        for path in (APP / root).rglob("*.py"):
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
