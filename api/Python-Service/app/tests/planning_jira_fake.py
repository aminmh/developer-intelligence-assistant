"""A Jira Data Center stand-in: a transport over a list of issues. It answers only what the client is known to ask."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from infra.public_https import Answer

BASE = "https://jira.example.com/jira"
STATUSES = {"1": ("To Do", "new"), "3": ("In Progress", "indeterminate"), "4": ("In Review", "indeterminate"), "6": ("Done", "done"), "7": ("Rejected", "done")}


def status(identity: str) -> dict[str, Any]:
    name, category = STATUSES[identity]
    return {"id": identity, "name": name, "statusCategory": {"key": category}}


def issue(key: str, title: str = "", state: str = "1", *, assignee: str | None = None, points: float | None = None, epic: str | None = None, changes=(), blocked_by=(),
          blocks=(), **fields: Any) -> dict[str, Any]:
    """``changes``: (time, "status" or "assignee", from, to)."""
    def link(other: str, direction: str) -> dict[str, Any]:
        key_, _, state_ = other.partition(":")
        return {"type": {"inward": "is blocked by", "outward": "blocks"}, direction: {"key": key_, "fields": {"status": status(state_ or "1")}}}
    return {"key": key, "fields": {
        "summary": title or key, "status": status(state), "issuetype": {"name": "Story"}, "priority": {"name": "Medium"}, "components": [], "labels": [],
        "assignee": {"name": assignee, "key": f"JIRAUSER-{assignee}", "displayName": assignee.title(), "emailAddress": f"{assignee}@example.com"} if assignee else None, "created": "2026-11-01T09:00:00.000+0000",
        "updated": "2026-12-20T09:00:00.000+0000", "resolutiondate": "2026-12-20T09:00:00.000+0000" if STATUSES[state][1] == "done" else None, "duedate": None, "fixVersions": [],
        "customfield_10002": points, "customfield_10001": epic, "issuelinks": [link(other, "inwardIssue") for other in blocked_by] + [link(other, "outwardIssue") for other in blocks],
        "security": None, "description": f"About {key}", **fields},
        "changelog": {"histories": [{"created": at, "items": [{"field": field, "from": before, "to": after}]} for at, field, before, after in changes]}}


class FakeJira:
    def __init__(self, *issues: dict[str, Any]):
        self.issues = {row["key"]: row for row in issues}
        self.sprints: list[dict[str, Any]] | None = []
        self.calls: list[tuple[str, str, Any]] = []
        self.searches: list[dict[str, Any]] = []
        self.token, self.page, self.refuse = "Bearer t0ken", 100, {}

    def __call__(self, method: str, url: str, headers: dict[str, str], body: Any = None) -> Answer:
        parts = urlsplit(url)
        assert url.startswith(BASE + "/"), url
        path, query = parts.path.removeprefix("/jira"), parse_qs(parts.query)
        self.calls.append((method, path, body))
        if headers["Authorization"] != self.token:
            return Answer(401, {}, None)
        for pattern, answer in self.refuse.items():
            if re.search(pattern, path + str((body or {}).get("jql", "") if isinstance(body, dict) else "")):
                return answer
        found = self._answer(method, path, query, body)
        return Answer(404, {}, {"errorMessages": ["not found"]}) if found is None else found if isinstance(found, Answer) else Answer(200, {}, found)

    def _answer(self, method: str, path: str, query: dict[str, list[str]], body: Any) -> Any:
        if path == "/rest/api/2/serverInfo":
            return {"version": "9.12.4", "deploymentType": "Server"}
        if path == "/rest/api/2/myself":
            return {"name": "dia", "displayName": "DIA account"}
        if path == "/rest/api/2/field":
            return [{"id": "summary", "name": "Summary"}, {"id": "customfield_10001", "name": "Epic Link", "schema": {"type": "any", "custom": "com.pyxis.greenhopper.jira:gh-epic-link"}},
                    {"id": "customfield_10002", "name": "Story Points", "schema": {"type": "number", "custom": "x:float"}}]
        if path == "/rest/api/2/status":
            return [status(identity) for identity in STATUSES]
        if match := re.fullmatch(r"/rest/api/2/project/(\w+)", path):
            return {"key": match[1]} if match[1] in ("SHOP", "WEB") else None
        if path == "/rest/agile/1.0/board/12/configuration":
            return {"name": "Shop board", "filter": {"id": "77"}, "estimation": {"type": "field", "field": {"fieldId": "customfield_10002"}}}
        if path == "/rest/api/2/filter/77":
            return {"name": "Shop filter", "jql": 'project = SHOP AND text ~ "order by mail" ORDER BY Rank ASC'}
        if path == "/rest/agile/1.0/board/12/sprint":
            return Answer(400, {}, {"errorMessages": ["The board does not support sprints"]}) if self.sprints is None else {"values": self.sprints, "isLast": True}
        if path == "/rest/api/2/version/300":
            return {"name": "2.0", "releaseDate": "2027-02-01"}
        if path == "/rest/api/2/search" and method == "POST":
            self.searches.append(body)
            keys = re.search(r"key in \(([^)]*)\)", body["jql"])
            rows = [row for key, row in sorted(self.issues.items()) if not keys or key in keys[1].split(", ")]
            size = min(body["maxResults"], self.page)
            return {"issues": [self._shown(row, body) for row in rows[body["startAt"]:body["startAt"] + size]], "total": len(rows)}
        if match := re.fullmatch(r"/rest/api/2/issue/([\w-]+)", path):
            return self.issues.get(match[1])
        if (match := re.fullmatch(r"/rest/api/2/issue/([\w-]+)/assignee", path)) and method == "PUT":
            self.issues[match[1]]["fields"]["assignee"] = {"name": body["name"], "displayName": body["name"].title()}
            return Answer(204, {}, None)
        return None

    @staticmethod
    def _shown(row: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        """Only what was asked for, as Jira does."""
        return {"key": row["key"], "fields": {name: row["fields"].get(name) for name in body["fields"]}} | ({"changelog": row["changelog"]} if "changelog" in body.get("expand", []) else {})
