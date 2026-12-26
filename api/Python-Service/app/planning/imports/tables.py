"""Turns a table into roadmap items: which row is the header, what each column means, and what each cell says."""
from __future__ import annotations

import re

from planning import values

FIELDS = ("title", "detail", "status", "owner", "goal", "start_on", "due_on", "size", "priority", "jira_key", "reference")
MAX_ITEMS = 2_000
HEADER_SEARCH_ROWS = 20
_NAMES = {
    "title": ("title", "summary", "name", "item", "feature", "task", "initiative", "story", "deliverable", "epic name", "what", "work item", "project"),
    "detail": ("description", "details", "detail", "notes", "comment", "comments", "scope"),
    "status": ("status", "state", "progress"),
    "owner": ("owner", "assignee", "assigned to", "responsible", "lead", "team", "who"),
    "goal": ("goal", "goals", "objective", "okr", "theme", "outcome", "strategic goal"),
    "start_on": ("start", "start date", "target start", "begin", "from", "planned start"),
    "due_on": ("due", "due date", "end", "end date", "target end", "deadline", "target date", "finish", "until", "release date", "delivery date", "when", "quarter", "target", "eta"),
    "size": ("size", "estimate", "effort", "story points", "points", "days", "t-shirt size", "story point estimate", "original estimate"),
    "priority": ("priority", "importance", "moscow", "prio"),
    "jira_key": ("key", "issue key", "jira", "jira key", "issue", "ticket", "jira ticket", "issue id", "jira link"),
    "reference": ("id", "ref", "reference", "nr", "no", "number", "#"),
}
_FIELD_OF = {name: field for field, names in _NAMES.items() for name in names}


def field_of(header: str, known: dict[str, str | None] | None = None) -> str | None:
    """What a column title means. Jira writes its own fields as ``Custom field (Story Points)``. ``known`` is what a person
    said about this roadmap's columns before; None there means the column is not used."""
    if known and header in known:
        return known[header]
    bare = " ".join(header.lower().replace("_", " ").split()).strip(" :*")
    if match := re.fullmatch(r"custom field \((.+)\)", bare):
        bare = match[1]
    return _FIELD_OF.get(bare)


def find_header(rows: list[list[str]], known: dict[str, str | None] | None = None) -> int | None:
    """The row with the most known column titles, a title among them."""
    best, row_index = 0, None
    for index, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        fields = {field for cell in row if (field := field_of(cell, known))}
        if "title" in fields and len(fields) > best:
            best, row_index = len(fields), index
    if row_index is None:  # unknown titles: the first row with two texts, for the operator to map
        row_index = next((index for index, row in enumerate(rows[:HEADER_SEARCH_ROWS]) if sum(1 for cell in row if cell) >= 2), None)
    return row_index


def guess_mapping(header: list[str], known: dict[str, str | None] | None = None) -> dict[str, int]:
    """Field -> column. A column a person chose wins, then the first one that means the field."""
    mapping: dict[str, int] = {}
    chosen = [index for index, cell in enumerate(header) if known and known.get(cell)]
    for index in [*chosen, *(index for index in range(len(header)) if index not in chosen)]:
        field = field_of(header[index], known)
        if field and field not in mapping:
            mapping[field] = index
    return mapping


def items_from(rows: list[list[str]], header: int, mapping: dict[str, int], section: str = "") -> tuple[list[dict], list[str]]:
    """The items below the header, and what the operator should check."""
    def column(field: str) -> list[str]:
        index = mapping.get(field)
        return [row[index] if index is not None and index < len(row) else "" for row in rows[header + 1:]]

    columns = {field: column(field) for field in FIELDS if field in mapping}
    warnings: list[str] = []
    dates = [value for field in ("start_on", "due_on") for value in columns.get(field, []) if value]
    order = values.day_first(dates)
    if order is None and any(values.is_ambiguous(value) for value in dates):
        warnings.append("Dates such as 03/04/2027 were read as day/month/year. Check them.")
    unread: dict[str, set[str]] = {}
    items: list[dict] = []
    for index in range(len(rows) - header - 1):
        cell = {field: columns[field][index] for field in columns}
        title = cell.get("title", "")
        if not title or title == rows[header][mapping["title"]]:  # an empty row, or the header repeated on a new page
            continue
        if len(items) >= MAX_ITEMS:
            warnings.append(f"Only the first {MAX_ITEMS} items were read.")
            break
        item = {"title": title[:300], "detail": cell.get("detail", ""), "owner": cell.get("owner", "")[:200],
                "goal": cell.get("goal", "")[:200], "reference": cell.get("reference", "")[:100], "section": section,
                "status": "todo", "start_on": None, "due_on": None, "size": None, "priority": None,
                "jira_key": values.jira_key_of(cell.get("jira_key", "")) or values.jira_key_in_prose(title)}
        readers = {"status": values.status_of, "size": values.size_of, "priority": values.priority_of,
                   "start_on": lambda text: values.date_of(text, end=False, days_first=order is not False),
                   "due_on": lambda text: values.date_of(text, days_first=order is not False)}
        for field, read in readers.items():
            if text := cell.get(field, ""):
                found = read(text)
                if found is None:
                    unread.setdefault(field, set()).add(text[:40])
                else:
                    item[field] = found
        if item["start_on"] and item["due_on"] and item["start_on"] > item["due_on"]:
            warnings.append(f"“{title[:60]}” starts after it is due.")
        items.append(item)
    labels = {"status": "Status", "size": "Size", "priority": "Priority", "start_on": "Start date", "due_on": "Due date"}
    warnings += [f"{labels[field]} not understood, so left empty{' (status: to do)' if field == 'status' else ''}: "
                 f"{', '.join(sorted(texts)[:5])}{' and others' if len(texts) > 5 else ''}." for field, texts in unread.items()]
    return items, warnings[:20]
