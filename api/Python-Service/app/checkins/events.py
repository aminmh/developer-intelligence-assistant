"""Check-ins from normalized source events: GitHub CI, pull requests, Dependabot and custom events
(.archcore/check-in-calendar/check-in-source-events.spec.md).

Rules decide which active events open check-ins; the source's own recovery resolves them. A recovery walks the
lifecycle's allowed moves (to awaiting verification, then resolved) so every step stays in the activity log.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable

from checkins.policy import assign_owner, due_at
from checkins.rules import SOURCE_EVENTS, RuleStore, match_event
from checkins.store import CheckInStore

SOURCES = ("github", "custom")
STATES = ("active", "recovered")
SEVERITIES = ("critical", "high", "medium", "low")
MAX_DETAILS_BYTES = 2048
MAX_BATCH = 200
_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@#-]{0,199}$")
REASON_RECOVERED = "source_recovered"
# Statuses a recovery resolves, with the allowed path to "resolved" from each.
_RESOLVE_PATH = {"open": ("awaiting_verification", "resolved"), "in_progress": ("awaiting_verification", "resolved"),
                 "snoozed": ("in_progress", "awaiting_verification", "resolved"), "awaiting_verification": ("resolved",)}


class EventError(ValueError):
    """A malformed event; the message names the first problem (spec F3)."""


def normalize_event(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise EventError("An event must be an object.")
    source, type_, key, state = raw.get("source"), raw.get("type"), raw.get("key"), raw.get("state")
    if source not in SOURCES:
        raise EventError(f"event source must be one of {', '.join(SOURCES)}.")
    if type_ not in SOURCE_EVENTS:
        raise EventError(f"event type must be one of {', '.join(SOURCE_EVENTS)}.")
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise EventError("event key must be 1-200 letters, digits or . _ : / @ # -")
    if state not in STATES:
        raise EventError("event state must be active or recovered.")
    title = raw.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > 300:
        raise EventError("event title must be text of at most 300 characters.")
    url = raw.get("url")
    if url is not None and (not isinstance(url, str) or len(url) > 1024 or not re.match(r"^https?://", url, re.I)):
        raise EventError("event url must be an http(s) link.")
    severity = raw.get("severity")
    if severity is not None and severity not in SEVERITIES:
        raise EventError(f"event severity must be one of {', '.join(SEVERITIES)}.")
    details = raw.get("details") or {}
    if not isinstance(details, dict) or len(json.dumps(details, default=str)) > MAX_DETAILS_BYTES:
        raise EventError("event details must be an object of at most 2 KB.")
    occurred_at = raw.get("occurred_at")
    return {"source": source, "type": type_, "key": key, "state": state, "title": " ".join(title.split()),
            "url": url, "severity": severity, "details": details,
            "occurred_at": occurred_at if isinstance(occurred_at, str) and len(occurred_at) <= 40 else None}


def fingerprint(event: dict[str, Any]) -> str:
    return f"{event['source']}:{event['type']}:{event['key']}"


def _evidence(event: dict[str, Any]) -> dict[str, Any]:
    return {key: event.get(key) for key in ("type", "key", "url", "occurred_at", "details")}


def _resolve(store: CheckInStore, check_in: dict[str, Any], actor: str) -> bool:
    path = _RESOLVE_PATH.get(check_in["status"])
    if not path:
        return False
    for status in path:
        store.transition(check_in["id"], status, actor=actor, reason=REASON_RECOVERED)
    return True


def derive_from_events(project_id: str, source: str, events: Iterable[dict[str, Any]], store: CheckInStore, *,
                       rules: list[dict[str, Any]] | None = None, complete_types: Iterable[str] = (),
                       sync_owner: str | None = None) -> dict[str, int]:
    """Apply one batch of normalized events from ``source``; ``complete_types`` lists the types the batch holds in full."""
    if rules is None:
        rules = RuleStore(store.path).rules(project_id)
    counts = {"created": 0, "updated": 0, "reopened": 0, "resolved": 0}
    seen: set[str] = set()
    for event in events:
        key = fingerprint(event)
        seen.add(key)
        existing = store.find(project_id, key)
        if event["state"] == "recovered":
            if existing is not None and _resolve(store, existing, source):
                counts["resolved"] += 1
            continue
        if existing is None:
            rule = next((r for r in rules if match_event(r, event)), None)
            if rule is None:
                continue
            then = rule["then"]
            severity = (event["severity"] or "medium") if then["severity"] == "from_count" else then["severity"]
            owner = assign_owner([s for s in then["assign"] if s != "codeowners"], store=store, project_id=project_id,
                                 sync_owner=sync_owner)  # source events name no file, so CODEOWNERS does not apply
            store.create(project_id, key, title=event["title"], kind="reactive", source=source, severity=severity,
                         evidence=_evidence(event), actor=source, owner_sub=owner,
                         due_at=due_at(severity, days=then["due_days"]), rule_id=rule["id"],
                         rule_version=rule.get("version"), quiet_hours=rule["verify"]["quiet_hours"])
            counts["created"] += 1
            continue
        store.update(existing["id"], title=event["title"], evidence=_evidence(event), actor=source)
        if existing["status"] == "resolved":
            store.transition(existing["id"], "open", actor=source, reason="regressed")
            counts["reopened"] += 1
        else:
            counts["updated"] += 1
    for type_ in complete_types:
        prefix = f"{source}:{type_}:"
        for check_in in store.list(project_id=project_id, limit=1000):
            if check_in["fingerprint"].startswith(prefix) and check_in["fingerprint"] not in seen:
                if _resolve(store, check_in, source):
                    counts["resolved"] += 1
    return counts
