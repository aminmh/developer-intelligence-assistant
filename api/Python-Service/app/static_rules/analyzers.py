"""Scans of an indexed archive with the shared static-rule engine (pinned, offline Semgrep CE).

Execution, sandboxing and normalization live in :mod:`static_rules.engine`; this module adds
the built-in ruleset, the per-run rule merge and the scored-category filter.
"""
from __future__ import annotations

from pathlib import Path
import shutil  # noqa: F401 - kept for tests that patch analyzers.shutil
import subprocess  # noqa: F401 - kept for tests that patch analyzers.subprocess
from typing import Any

import yaml

from inspection.source_inventory import AssessmentError, MAX_FINDINGS
from static_rules.engine import (
    MAX_OUTPUT_BYTES, SEMGREP_VERSION, TIMEOUT_SECONDS, EngineUnavailable, RuleRejected, default_engine,
)
from static_rules.rules import framework_gate_matches, validate_rule_yaml

BUILTIN_RULESET_VERSION = "code-quality-builtins-6"
MAX_RESULT_COUNT = MAX_FINDINGS // 2
SCORED_CATEGORIES = {"security", "clean_code", "maintainability", "reliability", "performance"}
ANALYZER_REGISTRY = {
    "semgrep": {
        "version": SEMGREP_VERSION,
        "execution": "offline-local-rules",
        "timeout_seconds": TIMEOUT_SECONDS,
        "output_bytes": MAX_OUTPUT_BYTES,
        "findings": MAX_RESULT_COUNT,
    }
}

BUILTIN_RULES_PATH = Path(__file__).parent / "rules" / "builtin.yml"


class AnalyzerUnavailable(RuntimeError):
    pass


def validate_semgrep_yaml(document: str) -> None:
    """Check the app's rule format, then let the pinned local CLI reject invalid syntax."""
    validate_rule_yaml(document)
    try:
        default_engine().validate(document)
    except EngineUnavailable as exc:
        raise AssessmentError("The pinned Semgrep validator is unavailable in this API runtime. " + str(exc)) from exc
    except RuleRejected as exc:
        raise AssessmentError(str(exc)) from exc


def builtin_rules() -> list[dict[str, Any]]:
    return yaml.safe_load(BUILTIN_RULES_PATH.read_text(encoding="utf-8"))["rules"]


def installed_versions(archive_data: bytes) -> dict[str, str] | None:
    """Installed package versions (lowercased name -> version) for version-gated rules; None when unknown."""
    try:
        from knowledge.service import installed_packages

        records, _ = installed_packages(archive_data)
    except Exception:  # noqa: BLE001 - gated rules are then skipped, never run against an unknown version
        return None
    versions = {}
    for record in records:
        name, version = getattr(record, "name", None), getattr(record, "version", None)
        if name and version:
            versions[str(name).lower()] = str(version)
    return versions


def needs_installed_versions(custom_rule_sets: list[dict[str, Any]]) -> bool:
    return any("framework-versions" in item.get("yaml", "") for item in custom_rule_sets)


def _rule_document(custom_rule_sets: list[dict[str, Any]], include_builtins: bool,
                   installed: dict[str, str] | None = None) -> tuple[str, list[dict[str, Any]], list[str], list[str]]:
    merged = builtin_rules() if include_builtins else []
    categories = {rule["metadata"]["category"] for rule in merged}
    languages = {language for rule in merged for language in rule["languages"]}
    snapshots = []
    for item in custom_rule_sets:
        parsed = validate_rule_yaml(item["yaml"])
        snapshots.append({"rule_id": item["rule_id"], "content_hash": item["content_hash"],
                          "title": item["title"], "yaml": item["yaml"]})
        if len(merged) + len(parsed) > 100:
            raise AssessmentError("At most 100 rules can run in one assessment.")
        for index, rule in enumerate(parsed):
            if not framework_gate_matches(rule, installed):
                continue
            copied = dict(rule)
            copied["id"] = f"custom-{item['rule_id']}-{index}"
            merged.append(copied)
            category = (copied.get("metadata") or {}).get("category")
            if category:
                categories.add(category)
            languages.update(copied["languages"])
    return yaml.safe_dump({"rules": merged}, sort_keys=False, allow_unicode=True), snapshots, sorted(categories), sorted(languages)


def _normalize_results(findings: list[dict[str, Any]], allowed_files: set[str]) -> list[dict[str, Any]]:
    """Keep engine matches on inventoried files in a scored category, in the assessment shape."""
    normalized = []
    for item in findings:
        category = (item.get("metadata") or {}).get("category")
        if item.get("path") not in allowed_files or category not in SCORED_CATEGORIES:
            continue
        row = {"file": item["path"], "line": item["line"], "rule": item["rule"], "category": category,
               "message": str(item.get("message", ""))[:240], "severity": item.get("severity", "WARNING"),
               "kind": "finding", "fingerprint": item.get("fingerprint"),
               "context_fingerprint": item.get("context_fingerprint")}
        if item.get("fix_diff"):
            row["fix_diff"] = item["fix_diff"]
        normalized.append(row)
        if len(normalized) >= MAX_RESULT_COUNT:
            break
    return normalized


def run_semgrep(archive_data: bytes, source_files: list[str], custom_rule_sets: list[dict[str, Any]],
                include_builtins: bool = True, autofix: bool = True, sarif: bool = False,
                installed: dict[str, str] | None = None) -> dict[str, Any]:
    if installed is None and needs_installed_versions(custom_rule_sets):
        installed = installed_versions(archive_data)
    rules_yaml, snapshots, categories, languages = _rule_document(custom_rule_sets, include_builtins, installed)
    allowed = set(source_files)
    base = {"findings": [], "rules": snapshots, "categories": categories, "languages": languages,
            "version": ANALYZER_REGISTRY["semgrep"]["version"], "suppressed": 0, "sarif": None}
    if not allowed or yaml.safe_load(rules_yaml).get("rules") == []:
        return base
    try:
        result = default_engine().scan(archive_data, source_files, rules_yaml, autofix=autofix, sarif=sarif,
                                       max_results=MAX_RESULT_COUNT * 2)
    except EngineUnavailable as exc:
        raise AnalyzerUnavailable(str(exc)) from exc
    return {**base, "findings": _normalize_results(result["findings"], allowed),
            "suppressed": result["suppressed"], "version": result["version"], "sarif": result.get("sarif")}
