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


# ---- subscriptions and delivery (spec 9-11, F1-F3; plan T44) ---------------------------------------------------------

import pytest  # noqa: E402

from checkins.digest import DigestSubscriptions, SmtpSettings, send_due_digests  # noqa: E402

SMTP = SmtpSettings(host="smtp.example.com", port=587, user="u", password="p", sender="dia@example.com", starttls=True)


def _setup(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    subscriptions = DigestSubscriptions(store.path)
    subscriptions.subscribe("amin", "amin@example.com", 6)
    subscriptions.subscribe("sara", "sara@example.com", 9)
    _add(store, "late", due=datetime(2026, 12, 7, 23, 59, 59, tzinfo=timezone.utc))
    _add(store, "sara-late", due=datetime(2026, 12, 7, 23, 59, 59, tzinfo=timezone.utc), owner="sara")
    return store, subscriptions


def test_due_digests_are_sent_once_a_day(tmp_path):
    store, subscriptions = _setup(tmp_path)
    mails = []
    send = lambda settings, to, subject, text: mails.append((to, subject, text))  # noqa: E731
    report = send_due_digests(store, now=NOW, app_url=APP, settings=SMTP, sender=send)  # 07:00 UTC
    assert report == {"configured": True, "sent": 1, "empty": 0, "failed": 0}
    assert [to for to, _, _ in mails] == ["amin@example.com"], "sara's hour (09) has not come yet"
    assert "Check-in late" in mails[0][2]
    assert subscriptions.subscription("amin")["last_sent_at"].startswith("2026-12-09T07:00")
    again = send_due_digests(store, now=NOW + timedelta(hours=3), app_url=APP, settings=SMTP, sender=send)
    assert again["sent"] == 1 and [to for to, _, _ in mails] == ["amin@example.com", "sara@example.com"]
    tomorrow = send_due_digests(store, now=NOW + timedelta(days=1), app_url=APP, settings=SMTP, sender=send)
    assert tomorrow["sent"] == 1, "a new UTC day brings a new digest"


def test_empty_digests_are_not_sent_and_failures_are_retried(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    subscriptions = DigestSubscriptions(store.path)
    subscriptions.subscribe("amin", "amin@example.com", 0)
    mails = []
    report = send_due_digests(store, now=NOW, app_url=APP, settings=SMTP, sender=lambda *a: mails.append(a))
    assert (report["empty"], mails) == (1, [])
    _add(store, "late", due=datetime(2026, 12, 7, 23, 59, 59, tzinfo=timezone.utc))

    def broken(*_args):
        raise OSError("connection refused")

    report = send_due_digests(store, now=NOW, app_url=APP, settings=SMTP, sender=broken)
    assert report["failed"] == 1
    assert subscriptions.subscription("amin")["last_sent_at"] is None, "a failed digest is tried again"


def test_without_smtp_nothing_is_sent(tmp_path, monkeypatch):
    store, subscriptions = _setup(tmp_path)
    monkeypatch.delenv("CHECKIN_SMTP_HOST", raising=False)
    report = send_due_digests(store, now=NOW, app_url=APP, sender=lambda *a: pytest.fail("must not send"))
    assert report == {"configured": False, "sent": 0, "empty": 0, "failed": 0}
    assert subscriptions.subscription("amin")["last_sent_at"] is None


@pytest.mark.parametrize("email, hour", [("not-an-address", 6), ("a@b.c", 24), ("a@b.c", -1), ("x" * 250 + "@b.c", 6)])
def test_subscriptions_are_validated(tmp_path, email, hour):
    with pytest.raises(ValueError):
        DigestSubscriptions(tmp_path / "checkins.sqlite").subscribe("amin", email, hour)


def test_digest_routes_act_for_the_named_user(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from checkins import http

    store = CheckInStore(tmp_path / "checkins.sqlite")
    _add(store, "late", due=datetime(2026, 12, 7, 23, 59, 59, tzinfo=timezone.utc))
    monkeypatch.setattr(http, "_store", lambda: store)
    monkeypatch.setenv("RAG_CALLBACK_SECRET", "s" * 32)
    monkeypatch.delenv("CHECKIN_SMTP_HOST", raising=False)
    app = FastAPI()
    app.include_router(http.router)
    client = TestClient(app, headers={"x-internal-secret": "s" * 32, "x-user-id": "amin"})
    assert client.get("/checkins/digest/subscription").json() == {
        "subscription": None, "weekly_budget": 10, "smtp_configured": False}
    saved = client.put("/checkins/digest/subscription", json={"email": "amin@example.com", "hour_utc": 6, "weekly_budget": 5})
    assert saved.status_code == 200
    assert (saved.json()["subscription"]["email"], saved.json()["weekly_budget"]) == ("amin@example.com", 5)
    assert client.put("/checkins/digest/subscription", json={"email": "nope", "hour_utc": 6}).status_code == 400
    assert client.put("/checkins/digest/subscription", json={"email": "a@b.c", "hour_utc": 6, "weekly_budget": 0}).status_code == 400
    # A refused request changes nothing (spec F3): the budget is not saved before the address is checked.
    assert client.put("/checkins/digest/subscription", json={"email": "nope", "hour_utc": 6, "weekly_budget": 7}).status_code == 400
    assert client.put("/checkins/digest/subscription", json={"email": "a@b.c", "hour_utc": 24, "weekly_budget": 7}).status_code == 400
    after = client.get("/checkins/digest/subscription").json()
    assert (after["subscription"]["email"], after["weekly_budget"]) == ("amin@example.com", 5)
    preview = client.get("/checkins/digest/preview").json()
    assert preview["count"] == 1 and "Check-in late" in preview["text"]
    assert client.delete("/checkins/digest/subscription").json() == {"unsubscribed": True}
    assert client.get("/checkins/digest/subscription", headers={"x-user-id": ""}).status_code == 400


def test_handoff_news_adds_one_line_to_the_digest(tmp_path, monkeypatch):
    from checkins import digest
    from handoff import assignments
    from handoff.store import HandoffStore

    monkeypatch.setattr(assignments, "_close_listeners", [])
    handoffs = HandoffStore(tmp_path / "handoffs.sqlite")
    monkeypatch.setattr("data_admin.paths.sqlite_files", lambda: {"handoffs": tmp_path / "handoffs.sqlite"})
    since = NOW - timedelta(days=1)
    assignments.apply_membership(handoffs, "shop", "amin", "operator", revisions=lambda p: (None, None))
    assignments.apply_membership(handoffs, "orders", "amin", "viewer", revisions=lambda p: (None, None))
    assert digest.handoff_news("amin", since) == ["orders", "shop"]
    assert digest.handoff_news("nina", since) == []
    store = CheckInStore(tmp_path / "checkins.sqlite")
    built = build_digest(store, "amin", since=since, now=NOW, app_url=APP)
    handoff_lines = [line for line in built["text"].splitlines() if line.startswith("Handoff:")]
    assert handoff_lines == [f"Handoff: new on orders, shop; see what changed and the notes for you: {APP}/?tab=handoff&project=orders"]
    quiet = build_digest(store, "amin", since=since, now=NOW, app_url=APP, handoff=lambda owner, since: [])
    assert "Handoff:" not in quiet["text"]


def test_handoff_news_ignores_backfill_and_a_missing_store(tmp_path, monkeypatch):
    from checkins import digest

    monkeypatch.setattr("data_admin.paths.sqlite_files", lambda: {"handoffs": tmp_path / "none.sqlite"})
    assert digest.handoff_news("amin", NOW) == []
