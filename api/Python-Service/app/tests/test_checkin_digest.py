"""Daily digest (.archcore/check-in-calendar/check-in-digest-and-noise-budget.spec.md 8-11, F1-F3; plan T43-T44)."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from checkins.digest import build_digest
from checkins.store import CheckInStore

NOW = datetime(2026, 12, 9, 7, 0, tzinfo=timezone.utc)  # a Wednesday morning, UTC
APP = "https://dia.example.com"


def _add(store: CheckInStore, key: str, *, due: datetime | None, severity: str = "medium", owner: str = "amin",
         created: datetime | None = None, status: str | None = None, held: bool = False, project: str = "pizza"):
    check_in = store.create(project, key, title=f"Check-in {key}", kind="reactive", source="sentry", severity=severity,
                            evidence={}, actor="sentry", owner_sub=owner, due_at=due.isoformat() if due else None)
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE check_ins SET created_at=?, held=? WHERE id=?",
                   ((created or NOW - timedelta(days=3)).isoformat(), int(held), check_in["id"]))
    if status == "dismissed":
        store.transition(check_in["id"], "dismissed", actor="amin", reason="noise")
    return check_in


def test_digest_lists_due_new_and_held_check_ins(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    end_of = lambda day: datetime(2026, 12, day, 23, 59, 59, tzinfo=timezone.utc)  # noqa: E731
    _add(store, "late", due=end_of(7), severity="high")
    _add(store, "today", due=end_of(9))
    _add(store, "new-later", due=end_of(14), created=NOW - timedelta(hours=5))
    _add(store, "old-later", due=end_of(14))
    _add(store, "held-low", due=end_of(16), severity="low", held=True)
    _add(store, "held-high", due=end_of(16), severity="high", held=True, created=NOW - timedelta(hours=2))
    _add(store, "dismissed", due=end_of(7), status="dismissed")
    _add(store, "someone-else", due=end_of(7), owner="sara")
    digest = build_digest(store, "amin", since=NOW - timedelta(days=1), now=NOW, app_url=APP)
    keys = {name: [item["fingerprint"] for item in items] for name, items in digest["sections"].items()}
    assert keys == {"overdue": ["late"], "due_today": ["today"], "held": ["held-high", "held-low"], "new": ["new-later"]}
    assert digest["count"] == 5
    assert digest["subject"] == "Check-ins: 1 overdue, 1 due today, 2 held, 1 new"
    text = digest["text"]
    assert "Overdue (1)" in text and "[high] Check-in late" in text
    assert f"{APP}/?project=pizza&checkin=" in text
    assert "old-later" not in text and "dismissed" not in text and "someone-else" not in text
    assert text.index("Overdue") < text.index("Due today") < text.index("Held") < text.index("New since")


def test_empty_digest(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    digest = build_digest(store, "amin", since=NOW - timedelta(days=1), now=NOW, app_url=APP)
    assert (digest["count"], digest["sections"]) == (0, {"overdue": [], "due_today": [], "held": [], "new": []})
