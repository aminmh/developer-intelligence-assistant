"""What the words of a roadmap mean: dates, sizes, priorities, statuses and Jira keys.

Shared by the import, which reads them from files, and by the API, which checks what a person typed.
"""
from __future__ import annotations

import calendar
import re
from datetime import date

STATUSES = ("todo", "in_progress", "blocked", "done", "dropped")
PRIORITIES = ("highest", "high", "medium", "low")
JIRA_KEY = re.compile(r"[A-Z][A-Z0-9_]{1,19}-\d{1,9}")
SIZE_DAYS = {"XS": 0.5, "S": 1.0, "M": 3.0, "L": 8.0, "XL": 15.0}
SIZE_WORDS = {"extra small": "XS", "small": "S", "medium": "M", "large": "L", "extra large": "XL"}
_STATUS_WORDS = {
    "todo": "todo to do open new backlog planned proposed idea not started selected for development ready upcoming next later",
    "in_progress": "in progress started doing active ongoing in development in review review testing in test wip now",
    "blocked": "blocked on hold waiting paused impeded",
    "done": "done closed resolved complete completed finished shipped released delivered live",
    "dropped": "dropped cancelled canceled rejected won't do wont do declined abandoned obsolete duplicate",
}
_PRIORITY_WORDS = {
    "highest": ("highest", "critical", "blocker", "urgent", "p0"), "high": ("high", "major", "must", "must have", "p1"),
    "medium": ("medium", "normal", "moderate", "should", "should have", "p2"),
    "low": ("low", "lowest", "minor", "trivial", "could", "could have", "nice to have", "won't have", "p3", "p4", "p5"),
}
# Whole phrases, longest first, so "not started" is never read as "started".
_STATUS_PHRASES = {
    "not started": "todo", "to do": "todo", "selected for development": "todo", "in progress": "in_progress",
    "in development": "in_progress", "in review": "in_progress", "in test": "in_progress", "on hold": "blocked",
    "won't do": "dropped", "wont do": "dropped"}
_STATUS_SINGLE = {word: status for status, words in _STATUS_WORDS.items() for word in words.split()
                  if word not in ("to", "do", "not", "in", "for", "on", "selected", "development", "won't", "wont")}
_MONTHS = {name.lower(): number for number in range(1, 13) for name in (calendar.month_name[number], calendar.month_abbr[number])}
_MONTHS["sept"] = 9


def status_of(text: str) -> str | None:
    """None when the word is unknown; the caller says so instead of guessing."""
    words = " ".join(re.sub(r"[^a-z' ]+", " ", text.lower().replace("’", "'")).split())
    if not words:
        return None
    for phrase, status in _STATUS_PHRASES.items():
        if phrase in words:
            return status
    return next((_STATUS_SINGLE[word] for word in words.split() if word in _STATUS_SINGLE), None)


def priority_of(text: str) -> str | None:
    words = " ".join(re.sub(r"[^a-z0-9' ]+", " ", text.lower().replace("’", "'")).split())
    return next((priority for priority, names in _PRIORITY_WORDS.items() if words in names), None)


def size_of(text: str) -> str | None:
    """XS to XL, days as ``3d``, or points as ``5p``; None when it is none of these."""
    value = " ".join(text.lower().split())
    if value.upper() in SIZE_DAYS:
        return value.upper()
    if value in SIZE_WORDS:
        return SIZE_WORDS[value]
    match = re.fullmatch(r"(\d{1,4}(?:[.,]\d{1,2})?)\s*(d|days?|w|weeks?|h|hours?|p|pts?|points?|sp)?", value)
    if not match:
        return None
    number, unit = float(match[1].replace(",", ".")), (match[2] or "p")[0]
    if number <= 0:
        return None
    if unit in "wh":
        number, unit = (number * 5 if unit == "w" else number / 8), "d"
    return f"{number:.4g}{'p' if unit in 'ps' else 'd'}"


def size_days(size: str | None) -> float | None:
    """Working days, or None for points: a team's points are not days."""
    if not size:
        return None
    return SIZE_DAYS.get(size) or (float(size[:-1]) if size.endswith("d") else None)


def jira_key_of(text: str) -> str | None:
    match = JIRA_KEY.search(text.upper())
    return match[0] if match else None


def jira_key_in_prose(text: str) -> str | None:
    """Only where a key is clearly meant: first in the text, in brackets or in an issue link. ``UTF-8`` is no issue."""
    match = (re.search(rf"/browse/({JIRA_KEY.pattern})\b", text) or re.match(rf"[\[(]?({JIRA_KEY.pattern})\b[\])]?\s*[:\-–—]?\s+\S", text)
             or re.search(rf"[\[(]({JIRA_KEY.pattern})[\])]", text))
    return match[1] if match else None


def _day(year: int, month: int, day: int) -> date | None:
    try:
        return date(year + 2000 if year < 100 else year, month, day)
    except ValueError:
        return None


def _last_day(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def period_of(text: str) -> tuple[date, date] | None:
    """First and last day of what the text names: a day, a month, a quarter, a half or a year."""
    value = " ".join(text.replace(",", " ").split()).lower()
    if match := re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)", value):
        found = _day(int(match[1]), int(match[2]), int(match[3]))
        return (found, found) if found else None
    if match := re.fullmatch(r"(?:q([1-4])|([1-4])q)[ /-]*(\d{4})|(\d{4})[ /-]*q([1-4])", value):
        year, last = int(match[3] or match[4]), int(match[1] or match[2] or match[5]) * 3
        return date(year, last - 2, 1), date(year, last, _last_day(year, last))
    if match := re.fullmatch(r"h([12])[ /-]*(\d{4})|(\d{4})[ /-]*h([12])", value):
        year, last = int(match[2] or match[3]), int(match[1] or match[4]) * 6
        return date(year, last - 5, 1), date(year, last, _last_day(year, last))
    if match := re.match(r"(\d{1,2})(?:st|nd|rd|th)?[ /.-]+([a-z]{3,9})\.?[ /.-]+(\d{4}|\d{2})(?!\d)", value):
        if match[2] in _MONTHS and (found := _day(int(match[3]), _MONTHS[match[2]], int(match[1]))):
            return found, found
    if match := re.match(r"([a-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)? (\d{4})(?!\d)", value):
        if match[1] in _MONTHS and (found := _day(int(match[3]), _MONTHS[match[1]], int(match[2]))):
            return found, found
    month = year = 0
    if match := re.fullmatch(r"([a-z]{3,9})\.?[ /-]*(\d{4})", value):
        month, year = _MONTHS.get(match[1], 0), int(match[2])
    elif match := re.fullmatch(r"(\d{4})[-/](\d{1,2})", value):
        month, year = int(match[2]), int(match[1])
    if 1 <= month <= 12 and 2000 <= year <= 2100:
        return date(year, month, 1), date(year, month, _last_day(year, month))
    if match := re.fullmatch(r"(20\d{2})", value):
        return date(int(match[1]), 1, 1), date(int(match[1]), 12, 31)
    return None


_NUMERIC = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})(?!\d)")


def day_first(values: list[str]) -> bool | None:
    """How a column writes 03/04/2027: True for day/month, False for month/day, None when no row settles it."""
    firsts, seconds = [], []
    for match in filter(None, (_NUMERIC.match(value.strip()) for value in values)):
        firsts.append(int(match[1]))
        seconds.append(int(match[2]))
    if any(number > 12 for number in firsts):
        return True
    return False if any(number > 12 for number in seconds) else None


def is_ambiguous(value: str) -> bool:
    match = _NUMERIC.match(value.strip())
    return bool(match) and int(match[1]) <= 12 and int(match[2]) <= 12 and match[1] != match[2]


def date_of(text: str, *, end: bool = True, days_first: bool = True) -> str | None:
    """YYYY-MM-DD; a longer period gives its last day, or its first when ``end`` is false."""
    value = text.strip()
    if match := _NUMERIC.match(value):
        day, month = (int(match[1]), int(match[2])) if days_first else (int(match[2]), int(match[1]))
        found = _day(int(match[3]), month, day)
        return found.isoformat() if found else None
    period = period_of(value)
    return period[1 if end else 0].isoformat() if period else None
