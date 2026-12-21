"""Daily check-in digest (.archcore/check-in-calendar/check-in-digest-and-noise-budget.spec.md 8-11, F1-F3).

One plain-text summary per owner: overdue, due today, held by the weekly budget, and new since the last digest. Each
check-in appears once, in the first section that fits. Only titles, severities, projects and links are included.
"""
from __future__ import annotations

import logging
import os
import re
import smtplib
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from checkins.store import CheckInStore, now_iso, parse_time

logger = logging.getLogger(__name__)

ACTIONABLE = ("open", "in_progress")
WAITING = ("open", "in_progress", "snoozed", "awaiting_verification")
SECTIONS = (("overdue", "Overdue"), ("due_today", "Due today"), ("held", "Held by your weekly budget"),
            ("new", "New since your last digest"))
SUBJECT_WORDS = {"overdue": "overdue", "due_today": "due today", "held": "held", "new": "new"}
SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _link(app_url: str, item: dict[str, Any]) -> str:
    return f"{app_url.rstrip('/')}/?project={quote(item['project_id'])}&checkin={quote(item['id'])}"


# (owner_sub, since) -> project ids where an assignment opened for the owner, or a note named them as successor.
HandoffNews = Callable[[str, datetime | None], list[str]]


def handoff_news(owner_sub: str, since: datetime | None) -> list[str]:
    """Handoff spec clause 53: projects with a new assignment or a note addressed to the owner since ``since``."""
    from data_admin.paths import sqlite_files

    path = sqlite_files()["handoffs"]
    if since is None or not Path(path).is_file():
        return []
    after = since.astimezone(timezone.utc).isoformat()
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
            rows = db.execute("""SELECT project_id FROM handoff_assignments WHERE subject=? AND started_at > ?
                                   AND opened_by != 'backfill'
                                 UNION SELECT project_id FROM handoff_notes WHERE successor_sub=? AND status='published'
                                   AND published_at > ?""", (owner_sub, after, owner_sub, after)).fetchall()
    except sqlite3.Error:  # the digest never fails over the handoff line
        logger.warning("checkin_digest_handoff_unavailable owner=%s", owner_sub)
        return []
    return sorted({row[0] for row in rows})


def build_digest(store: CheckInStore, owner_sub: str, *, since: datetime | None, now: datetime | None = None,
                 app_url: str = "", handoff: HandoffNews | None = None) -> dict[str, Any]:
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
    projects = (handoff or handoff_news)(owner_sub, since)
    if projects:  # one line, whatever the number of projects (handoff spec clause 53)
        names = ", ".join(projects[:5]) + (f" and {len(projects) - 5} more" if len(projects) > 5 else "")
        lines.append(f"Handoff: new on {names}; see what changed and the notes for you: "
                     f"{app_url.rstrip('/')}/?tab=handoff&project={quote(projects[0])}")
        lines.append("")
    lines.append("Change the address, hour or weekly budget in Runtime > Check-ins > Subscribe.")
    return {"owner_sub": owner_sub, "sections": sections, "count": sum(counts.values()), "handoff_projects": projects,
            "subject": subject if any(counts.values()) else "Check-ins: nothing new", "text": "\n".join(lines)}


# ---- subscriptions and delivery (spec 9-11, F1-F3) -----------------------------------------------------------------------

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]+$")


class DigestSubscriptions:
    """Who gets a daily digest, at which UTC hour, and when the last one went out (in ``checkins.sqlite``)."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS check_in_digest_subscriptions (
                owner_sub TEXT PRIMARY KEY, email TEXT NOT NULL, hour_utc INTEGER NOT NULL, last_sent_at TEXT,
                updated_at TEXT NOT NULL)""")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def subscription(self, owner_sub: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT owner_sub, email, hour_utc, last_sent_at FROM check_in_digest_subscriptions "
                             "WHERE owner_sub=?", (owner_sub,)).fetchone()
        return dict(row) if row else None

    def all(self) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT owner_sub, email, hour_utc, last_sent_at FROM check_in_digest_subscriptions "
                              "ORDER BY owner_sub").fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def validate(email: Any, hour_utc: Any) -> None:
        """Raise ``ValueError`` for an address or hour ``subscribe`` would refuse, writing nothing (spec F3)."""
        if not isinstance(email, str) or len(email) > 254 or not _EMAIL.fullmatch(email.strip()):
            raise ValueError("Give one e-mail address for the digest.")
        if isinstance(hour_utc, bool) or not isinstance(hour_utc, int) or not 0 <= hour_utc <= 23:
            raise ValueError("The digest hour is a whole UTC hour from 0 to 23.")

    def subscribe(self, owner_sub: str, email: str, hour_utc: int) -> dict[str, Any]:
        self.validate(email, hour_utc)
        with self._connect() as db:
            db.execute("INSERT INTO check_in_digest_subscriptions (owner_sub, email, hour_utc, updated_at) "
                       "VALUES (?, ?, ?, ?) ON CONFLICT(owner_sub) DO UPDATE SET email=excluded.email, "
                       "hour_utc=excluded.hour_utc, updated_at=excluded.updated_at",
                       (owner_sub, email.strip(), hour_utc, now_iso()))
        return self.subscription(owner_sub)  # type: ignore[return-value]

    def unsubscribe(self, owner_sub: str) -> bool:
        with self._connect() as db:
            return db.execute("DELETE FROM check_in_digest_subscriptions WHERE owner_sub=?", (owner_sub,)).rowcount > 0

    def mark_sent(self, owner_sub: str, moment: datetime) -> None:
        with self._connect() as db:
            db.execute("UPDATE check_in_digest_subscriptions SET last_sent_at=? WHERE owner_sub=?",
                       (moment.isoformat(), owner_sub))


@dataclass(frozen=True)
class SmtpSettings:
    host: str
    port: int
    user: str
    password: str
    sender: str
    starttls: bool


def smtp_settings() -> SmtpSettings | None:
    """SMTP from the environment; None when no host is configured (spec F1)."""
    host = os.environ.get("CHECKIN_SMTP_HOST", "").strip()
    if not host:
        return None
    return SmtpSettings(host=host, port=int(os.environ.get("CHECKIN_SMTP_PORT") or 587),
                        user=os.environ.get("CHECKIN_SMTP_USER", ""), password=os.environ.get("CHECKIN_SMTP_PASSWORD", ""),
                        sender=os.environ.get("CHECKIN_SMTP_FROM") or f"check-ins@{host}",
                        starttls=os.environ.get("CHECKIN_SMTP_STARTTLS", "true").lower() != "false")


def send_mail(settings: SmtpSettings, to: str, subject: str, text: str) -> None:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = settings.sender, to, subject
    message.set_content(text)
    client = smtplib.SMTP_SSL if settings.port == 465 else smtplib.SMTP
    with client(settings.host, settings.port, timeout=30) as smtp:
        if settings.starttls and settings.port != 465:
            smtp.starttls()
        if settings.user:
            smtp.login(settings.user, settings.password)
        smtp.send_message(message)


def send_due_digests(store: CheckInStore, *, now: datetime | None = None, app_url: str = "",
                     settings: SmtpSettings | None = None,
                     sender: Callable[[SmtpSettings, str, str, str], None] = send_mail) -> dict[str, Any]:
    """Send each subscriber's digest once per UTC day, at or after their hour (spec 9-11, F1-F2)."""
    report: dict[str, Any] = {"configured": False, "sent": 0, "empty": 0, "failed": 0}
    settings = settings or smtp_settings()
    if settings is None:
        return report
    report["configured"] = True
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    for subscription in DigestSubscriptions(store.path).all():
        last = parse_time(subscription["last_sent_at"]) if subscription["last_sent_at"] else None
        if moment.hour < subscription["hour_utc"] or (last is not None and last.date() >= moment.date()):
            continue
        digest = build_digest(store, subscription["owner_sub"], since=last or moment - timedelta(days=1), now=moment,
                              app_url=app_url)
        if not digest["count"]:
            report["empty"] += 1
            continue
        try:
            sender(settings, subscription["email"], digest["subject"], digest["text"])
        except Exception:  # noqa: BLE001 — F2: keep last_sent_at so the next round retries; go on with the others
            logger.warning("checkin_digest_failed owner=%s", subscription["owner_sub"], exc_info=True)
            report["failed"] += 1
            continue
        DigestSubscriptions(store.path).mark_sent(subscription["owner_sub"], moment)
        report["sent"] += 1
    return report
