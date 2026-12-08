"""One line of evidence per plan task or roadmap card, with one link to Sentry for all its issues
(.archcore/check-in-calendar/check-in-roadmap-and-exports.spec.md).

A task can cite dozens of check-ins; listing each is noise. The summary counts the cited items per source, how many are
closed, and turns every Sentry issue behind them into one Sentry search link. The link's base comes from a stored
permalink, so it works for sentry.io and self-hosted Sentry alike.
"""
from __future__ import annotations

import re
from typing import Any, Iterable
from urllib.parse import quote

# ".../issues/123/" — the base keeps the host and, for self-hosted Sentry, "organizations/<org>/".
_PERMALINK = re.compile(r"^(https?://[^\s?#]+?/)issues/\d+/?(?:[?#].*)?$")
CLOSED_STATES = frozenset({"resolved", "accepted", "dismissed"})
SOURCE_LABELS = {"checkins": "check-in", "gate": "release gate finding", "code_quality": "code-quality finding",
                 "routes": "slow route", "sentry": "Sentry issue", "contracts": "breaking contract change"}
SEARCH_PERIOD = "90d"


def sentry_base(permalinks: Iterable[str | None]) -> str | None:
    for link in permalinks:
        match = _PERMALINK.match(link or "")
        if match:
            return match.group(1)
    return None


def sentry_search_url(issue_ids: list[str], permalinks: dict[str, str | None]) -> str | None:
    """One issue: its permalink. Several: one Sentry issue search for all of them. None without a usable permalink."""
    ids = sorted(dict.fromkeys(str(issue_id) for issue_id in issue_ids if str(issue_id).isdigit()), key=int)
    if not ids:
        return None
    if len(ids) == 1 and _PERMALINK.match(permalinks.get(ids[0]) or ""):
        return permalinks[ids[0]]
    base = sentry_base(permalinks.get(issue_id) for issue_id in ids) or sentry_base(permalinks.values())
    if base is None:
        return None
    return f"{base}issues/?query={quote('issue.id:[' + ','.join(ids) + ']')}&statsPeriod={SEARCH_PERIOD}"


def sentry_issue_id(row: dict[str, Any]) -> str | None:
    """The Sentry issue behind an evidence row: an untracked issue, or a check-in from Sentry."""
    facts = (row.get("baseline") or {}).get("facts") or {}
    if row["source"] == "sentry" or facts.get("check_in_source") == "sentry":
        issue_id = facts.get("issue_id") or (row["evidence_id"].split(":", 1)[1] if row["source"] == "sentry" else None)
        return str(issue_id) if issue_id else None
    return None


def evidence_summary(evidence_ids: list[str], evidence: dict[str, dict[str, Any]],
                     issues: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Counts per source, how many are closed, and the Sentry issues as one link with their current event total."""
    rows = [evidence[ref] for ref in evidence_ids if ref in evidence]
    sentry_ids, others = [], {}
    for row in rows:
        issue_id = sentry_issue_id(row)
        if issue_id:
            sentry_ids.append(issue_id)
            continue
        bucket = others.setdefault(row["source"], {"source": row["source"], "label": SOURCE_LABELS.get(row["source"],
                                                                                                         row["source"]),
                                                     "count": 0, "closed": 0})
        bucket["count"] += 1
        bucket["closed"] += row["state"] in CLOSED_STATES
    sentry_rows = [row for row in rows if sentry_issue_id(row)]
    events = 0
    for row in sentry_rows:
        issue = issues.get(sentry_issue_id(row) or "")
        facts = row["baseline"]["facts"]
        events += int((issue or {}).get("count") or facts.get("event_count") or 0)
    permalinks = {issue_id: (issues.get(issue_id) or {}).get("permalink") for issue_id in sentry_ids}
    return {
        "total": len(rows),
        "closed": sum(1 for row in rows if row["state"] in CLOSED_STATES),
        "sentry": ({"issues": len(set(sentry_ids)), "events": events,
                    "closed": sum(1 for row in sentry_rows if row["state"] in CLOSED_STATES),
                    "url": sentry_search_url(sentry_ids, permalinks)} if sentry_ids else None),
        "others": sorted(others.values(), key=lambda bucket: bucket["source"]),
    }


def issue_index(sources: Any, project_id: str) -> dict[str, dict[str, Any]]:
    """The project's stored Sentry issues by id; empty when the store cannot be read (links then fall back to none)."""
    try:
        return {str(issue["issue_id"]): issue for issue in sources.sentry_issues(project_id)}
    except Exception:  # noqa: BLE001 — a missing Sentry store only costs the link and the live event count
        return {}
