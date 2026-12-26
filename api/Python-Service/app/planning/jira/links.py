"""What a pasted Jira link points to, and the query that reads it (.archcore/planning/planning.spec.md clauses 5-6)."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from planning.jira.client import JiraClient, balanced
from planning.values import JIRA_KEY

MAX_LINK_CHARS, MAX_JQL_CHARS = 4_000, 3_000
KINDS = {"board": "Board", "filter": "Filter", "search": "Search", "epic": "Epic", "release": "Release"}


class LinkRefused(ValueError):
    """The link cannot be used; the message says what to do."""


def _origin(url: str) -> tuple[str, int | None, str]:
    parts = urlsplit(url)
    return (parts.hostname or "").lower(), parts.port or (443 if parts.scheme == "https" else None), parts.path.rstrip("/")


def parse(url: str, base_url: str) -> tuple[str, str]:
    """Kind and reference of a link. DIA never opens an address outside the connected Jira."""
    url = url.strip()
    try:
        parts, (host, port, root) = urlsplit(url), _origin(base_url)
        same = parts.scheme == "https" and (parts.hostname or "").lower() == host and (parts.port or 443) == port
    except ValueError as exc:
        raise LinkRefused("This is not a link. Copy it from the address bar in Jira.") from exc
    if len(url) > MAX_LINK_CHARS or parts.scheme not in ("http", "https"):
        raise LinkRefused("This is not a link. Copy it from the address bar in Jira.")
    if not same or not (parts.path + "/").startswith(root + "/"):
        raise LinkRefused("This link points to another server. Use a link to the Jira that is connected to this project.")
    path, query = parts.path[len(root):], {name.lower(): values[0] for name, values in parse_qs(parts.query).items()}
    if re.search(r"/Portfolio|/plans?(/|$)|/roadmaps?/", path, re.I):
        raise LinkRefused("Jira has no way for DIA to read an Advanced Roadmaps plan. In the plan, export it as CSV and import that file, "
                          "or add links to the boards or filters behind the plan.")
    board = query.get("rapidview") or next(iter(re.findall(r"/boards/(\d+)", path)), None)
    if board and board.isdigit():
        return "board", board
    if (found := query.get("filter") or query.get("requestid")) and found.isdigit():
        return "filter", found
    if jql := query.get("jql"):
        if len(jql) > MAX_JQL_CHARS or not balanced(jql):
            raise LinkRefused("DIA can't read this search. Save it as a filter in Jira and use the link to that filter.")
        return "search", jql
    if version := re.search(r"/(?:versions|fixforversion)/(\d+)", path):
        return "release", version[1]
    if issue := re.search(rf"/browse/({JIRA_KEY.pattern})/?$", path):
        return "epic", issue[1]
    raise LinkRefused("DIA can read links to a board, filter, search, epic or release. Open one of these in Jira and copy its link.")


def resolve(client: JiraClient, kind: str, ref: str, epic_field: str | None) -> dict[str, Any]:
    """Label, query, board and release date of a link, read from Jira."""
    if kind == "board":
        board = client.board(ref)
        source = client.filter(str(int((board.get("filter") or {})["id"])))
        points = ((board.get("estimation") or {}).get("field") or {}).get("fieldId")
        return {"label": str(board.get("name") or f"Board {ref}"), "jql": _checked(source.get("jql")), "board_id": ref,
                "points_field": points if isinstance(points, str) and points.startswith("customfield_") else None}
    if kind == "filter":
        found = client.filter(ref)
        return {"label": str(found.get("name") or f"Filter {ref}"), "jql": _checked(found.get("jql"))}
    if kind == "search":
        return {"label": ref[:120], "jql": _checked(ref)}
    if kind == "release":
        found = client.version(ref)
        return {"label": str(found.get("name") or f"Release {ref}"), "jql": f"fixVersion = {int(ref)}"}
    found = client.issue(ref, ("summary",))
    under = f"cf[{int(epic_field.removeprefix('customfield_'))}] = {ref} OR " if epic_field else ""
    return {"label": f"{ref} {(found.get('fields') or {}).get('summary') or ''}".strip()[:200], "jql": f"{under}parent = {ref}"}


def _checked(jql: Any) -> str:
    if not isinstance(jql, str) or not balanced(jql):
        raise LinkRefused("Jira returned a query that DIA can't limit to the allowed projects.")
    return jql
