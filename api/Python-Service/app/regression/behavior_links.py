"""Links a rewritten test expectation to the behavior change it follows
(.archcore/agent-test-checks/agent-written-test-checks.spec.md clause 15)."""
from __future__ import annotations

from typing import Any

EXPECTATION_CHANGED = "expectation_changed"


def link_behavior(report: dict[str, Any]) -> None:
    """Clause 15: an ``expectation_changed`` finding on a route with replay differences or a suspected regression
    says the test was updated to match a behavior change, and lists that route."""
    section = report.get("test_changes")
    if not isinstance(section, dict):
        return
    changed_routes = set()
    for route in report.get("routes") or []:
        replay = route.get("replay") or {}
        if route.get("verdict") == "suspected_regression" or replay.get("differing"):
            changed_routes.add(f"{route.get('method') or 'ANY'} {route.get('path')}".strip())
    for finding in section.get("findings") or []:
        if finding.get("signal") != EXPECTATION_CHANGED:
            continue
        other = finding.get("other_side") or {}
        hits = {route for route in finding.get("reaches") or [] if route in changed_routes}
        if other.get("coordinated") and other.get("operation"):      # clause 39: the front end changed to match
            hits.add(other["operation"])
        finding["behavior_changed"] = bool(hits)
        finding["behavior_routes"] = sorted(hits)
