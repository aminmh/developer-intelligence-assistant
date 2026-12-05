"""Daily check-in digest (.archcore/check-in-calendar/check-in-digest-and-noise-budget.spec.md 8-11, F1-F3).

One plain-text summary per owner: overdue, due today, held by the weekly budget, and new since the last digest. Each
check-in appears once, in the first section that fits. Only titles, severities, projects and links are included.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from checkins.store import CheckInStore, parse_time

ACTIONABLE = ("open", "in_progress")
WAITING = ("open", "in_progress", "snoozed", "awaiting_verification")
SECTIONS = (("overdue", "Overdue"), ("due_today", "Due today"), ("held", "Held by your weekly budget"),
            ("new", "New since your last digest"))
SUBJECT_WORDS = {"overdue": "overdue", "due_today": "due today", "held": "held", "new": "new"}
SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _link(app_url: str, item: dict[str, Any]) -> str:
    return f"{app_url.rstrip('/')}/?project={quote(item['project_id'])}&checkin={quote(item['id'])}"


def build_digest(store: CheckInStore, owner_sub: str, *, since: datetime | None, now: datetime | None = None,
                 app_url: str = "") -> dict[str, Any]:
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    today = moment.date()
    sections: dict[str, list[dict[str, Any]]] = {name: [] for name, _ in SECTIONS}
    for item in store.list(owner_sub=owner_sub, limit=1000):
        due = parse_time(item["due_at"]) if item.get("due_at") else None
        if item["status"] in ACTIONABLE and due and due < moment and due.date() < today:
            sections["overdue"].append(item)
        elif item["status"] in ACTIONABLE and due and due.date() == today:
            sections["due_today"].append(item)
        elif item["status"] in WAITING and item.get("held"):
            sections["held"].append(item)
        elif item["status"] in WAITING and since is not None and parse_time(item["created_at"]) > since:
            sections["new"].append(item)
    order = lambda item: (SEVERITY_RANK.get(item["severity"], 9), item.get("due_at") or "", item["title"])  # noqa: E731
    for items in sections.values():
        items.sort(key=order)
    counts = {name: len(items) for name, items in sections.items()}
    subject = "Check-ins: " + ", ".join(f"{counts[name]} {SUBJECT_WORDS[name]}" for name, _ in SECTIONS if counts[name])
    lines = [f"Your check-ins for {today.isoformat()}", ""]
    for name, label in SECTIONS:
        if not sections[name]:
            continue
        lines.append(f"{label} ({len(sections[name])})")
        for item in sections[name]:
            due = f", due {item['due_at'][:10]}" if item.get("due_at") else ""
            lines.append(f"- [{item['severity']}] {item['title']} (project {item['project_id']}{due})")
            lines.append(f"  {_link(app_url, item)}")
        lines.append("")
    lines.append("Change the address, hour or weekly budget in Runtime > Check-ins > Subscribe.")
    return {"owner_sub": owner_sub, "sections": sections, "count": sum(counts.values()),
            "subject": subject if any(counts.values()) else "Check-ins: nothing new", "text": "\n".join(lines)}
