"""Shared fakes for the improvement-plan tests: every store the plan reads, in memory."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from checkins.plan_evidence import Sources
from checkins.store import CheckInStore

NOW = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


class FakeSources(Sources):
    def __init__(self, store: CheckInStore):
        super().__init__(store)
        self.checks: list[dict[str, Any]] = []
        self.findings: dict[str, list[dict[str, Any]]] = {}
        self.report_rows: list[dict[str, Any]] = []
        self.report_finding_rows: dict[str, list[dict[str, Any]]] = {}
        self.comparison: dict[str, Any] = {"current_revision": None, "baseline_revision": None,
                                           "current_revision_created_at": None, "routes": []}
        self.issues: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.broken: set[str] = set()

    def _guard(self, name: str) -> None:
        if name in self.broken:
            raise RuntimeError(f"{name} is down")

    def checkins(self, project_id):
        self._guard("checkins")
        return super().checkins(project_id)

    def regression_checks(self, project_id):
        self._guard("gate")
        return self.checks

    def gate_findings(self, check):
        self._guard("gate")
        return [dict(f) for f in self.findings.get(check["check_id"], [])]

    def reports(self, project_id):
        self._guard("code_quality")
        return self.report_rows

    def report_findings(self, project_id, report_id):
        self._guard("code_quality")
        return self.report_finding_rows.get(report_id, [])

    def route_comparison(self, project_id):
        self._guard("routes")
        return self.comparison

    def sentry_issues(self, project_id):
        self._guard("sentry")
        return self.issues

    def contract_events(self, project_id):
        self._guard("contracts")
        return self.events


def checkin(store: CheckInStore, fingerprint: str, *, severity: str = "high", source: str = "sentry",
            evidence: dict | None = None, owner: str | None = "dev-1", rule_id: str | None = None,
            project_id: str = "pizza", created: str | None = None) -> dict[str, Any]:
    created = created or ago(1)
    row = store.create(project_id, fingerprint, title=f"Problem {fingerprint}", kind="reactive", source=source,
                       severity=severity, evidence=evidence or {}, actor="test", owner_sub=owner, rule_id=rule_id)
    with store._connect() as db:
            db.execute("UPDATE check_ins SET created_at=?, updated_at=?, status_at=? WHERE id=?",
                       (created, created, created, row["id"]))
    return store.get(row["id"])


def set_status(store: CheckInStore, check_in_id: str, status: str) -> None:
    with store._connect() as db:
        db.execute("UPDATE check_ins SET status=?, status_at=? WHERE id=?", (status, NOW.isoformat(), check_in_id))


def model_answer(tasks: list[dict[str, Any]], **extra: Any):
    content = json.dumps({"summary": "State.", "themes": ["errors"], "tasks": tasks, "risks": ["none"], **extra})
    calls: list[dict[str, Any]] = []

    def call(prompt, **kwargs):
        calls.append({"prompt": prompt, **kwargs})
        return content, "test-model", "remote"

    call.calls = calls  # type: ignore[attr-defined]
    return call
