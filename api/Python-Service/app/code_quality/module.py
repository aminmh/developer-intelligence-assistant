"""Starts the Assessment."""
from __future__ import annotations


def start(host) -> None:
    from agent_tools.builtins import register_tools
    from agent_tools.static_rules import STATIC_RULE_TOOLS
    from code_quality.http import router
    from code_quality.performance import cleanup_stale_scripts

    host.app.include_router(router)
    register_tools("code-quality", STATIC_RULE_TOOLS)
    host.check_setting("live-scanner", _why_no_scanner)
    # Benchmarks run in API threads: none survive a restart, and their k6 scripts may hold secrets.
    host.on_startup("Benchmark script cleanup", cleanup_stale_scripts)


def _why_no_scanner() -> str | None:
    from code_quality.live_scanner import ScannerClient, ScannerUnavailable

    scanner = ScannerClient()
    if not scanner.token:
        return "LIVE_EGRESS_CONTROL_TOKEN is not set."
    try:
        scanner.versions()
    except ScannerUnavailable as exc:
        return str(exc)
    return None


def keep_data() -> None:
    from index.revision_removal import remove_with_revision
    from runs.store import register_recovery
    from telemetry.retention import keep_revisions

    remove_with_revision("assessment", _remove_reports)
    keep_revisions("assessment", "Has a Code Quality assessment report.", _reported_revisions)
    register_recovery("performance", _benchmarks_interrupted)


def _remove_reports(project_id: str, revision_id: str) -> None:
    from code_quality.service import remove_revision_reports

    remove_revision_reports(project_id, revision_id)


def _reported_revisions(project_id: str) -> set[str]:
    from code_quality.service import reported_revisions

    return reported_revisions(project_id)


def _benchmarks_interrupted(runs: list[dict]) -> None:
    from code_quality.performance import on_runs_interrupted

    on_runs_interrupted(runs)
