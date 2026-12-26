"""Jira Data Center calls (.archcore/planning/planning.spec.md clauses 5, 14-15, 21-22).

Everything here reads, except ``assign``. Every search is limited to the Jira projects an admin allowed, because the
shared account can see more than the members of a DIA project should.
"""
from __future__ import annotations

import base64
from typing import Any, Iterator
from urllib.parse import quote, urlencode

from infra.public_https import RemoteError, Transport, transport

PAGE = 100
MAX_ISSUES = 5_000
FIELDS = ("summary", "status", "issuetype", "priority", "assignee", "components", "labels", "created", "updated", "resolutiondate", "duedate",
          "fixVersions", "issuelinks", "security")


def _reason(data: Any) -> str:
    """Jira's own words for a refused request; it never repeats the token."""
    found = data if isinstance(data, dict) else {}
    texts = [*(found.get("errorMessages") or []), *(found.get("errors") or {}).values()]
    return " ".join(str(text) for text in texts if isinstance(text, str))[:240]


class JiraClient:
    def __init__(self, base_url: str, token: str, *, username: str = "", projects: list[str], send: Transport | None = None, private: bool = False):
        self.base_url, self.projects = base_url.rstrip("/"), projects
        self._auth = (f"Basic {base64.b64encode(f'{username}:{token}'.encode()).decode()}" if username else f"Bearer {token}")
        self._send = send or transport(private=private)

    def _call(self, method: str, path: str, params: dict[str, Any] | None = None, body: Any = None) -> Any:
        url = f"{self.base_url}{path}" + (f"?{urlencode(params)}" if params else "")
        # Without this header Jira treats a write from a script as a cross-site request.
        answer = self._send(method, url, {"Authorization": self._auth, "X-Atlassian-Token": "no-check"}, body)
        if answer.status in (401, 403) and method == "GET" or answer.status == 401:
            raise RemoteError("jira_credentials", "Jira refused the token, or the shared account may not read this.")
        if answer.status == 429:
            raise RemoteError("jira_busy", "Jira is limiting requests. The next sync continues.")
        if answer.status == 404:
            raise RemoteError("jira_not_found", "Jira doesn't have this, or the shared account can't see it.")
        if 300 <= answer.status < 400:
            raise RemoteError("jira_redirect", "Jira sent the request to another address. Enter the address people see after signing in.")
        if answer.status >= 400:
            reason = _reason(answer.data)
            raise RemoteError("jira_refused", f"Jira refused the request ({answer.status})" + (f": {reason}" if reason else "."))
        return answer.data

    def _object(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        found = self._call("GET", path, params)
        if not isinstance(found, dict):
            raise RemoteError("jira_invalid", "The address answers, but not like Jira. Include the path, such as /jira, when there is one.")
        return found

    def _list(self, path: str) -> list[dict[str, Any]]:
        found = self._call("GET", path)
        if not isinstance(found, list):
            raise RemoteError("jira_invalid", "The address answers, but not like Jira. Include the path, such as /jira, when there is one.")
        return [row for row in found if isinstance(row, dict)]

    # ---- what a sync reads -------------------------------------------------------------------------------------------

    def server(self) -> dict[str, Any]:
        return self._object("/rest/api/2/serverInfo")

    def account(self) -> dict[str, Any]:
        return self._object("/rest/api/2/myself")

    def project(self, key: str) -> dict[str, Any]:
        return self._object(f"/rest/api/2/project/{quote(key, safe='')}")

    def fields(self) -> list[dict[str, Any]]:
        return self._list("/rest/api/2/field")

    def statuses(self) -> dict[str, dict[str, str]]:
        """Status id -> name and category: new, indeterminate or done."""
        return {str(row["id"]): {"name": str(row.get("name") or ""), "category": str((row.get("statusCategory") or {}).get("key") or "new")}
                for row in self._list("/rest/api/2/status") if row.get("id") is not None}

    def board(self, board_id: str) -> dict[str, Any]:
        return self._object(f"/rest/agile/1.0/board/{board_id}/configuration")

    def filter(self, filter_id: str) -> dict[str, Any]:
        return self._object(f"/rest/api/2/filter/{filter_id}")

    def version(self, version_id: str) -> dict[str, Any]:
        return self._object(f"/rest/api/2/version/{version_id}")

    def sprints(self, board_id: str) -> list[dict[str, Any]]:
        """Sprints of a board. A Kanban board has none and answers with a refusal."""
        found, start = [], 0
        while len(found) < 500:
            try:
                page = self._object(f"/rest/agile/1.0/board/{board_id}/sprint", {"startAt": start, "maxResults": 50})
            except RemoteError as exc:
                if exc.code == "jira_refused":
                    return []
                raise
            rows = [row for row in page.get("values") or [] if isinstance(row, dict)]
            found += rows
            start += len(rows)
            if page.get("isLast", True) or not rows:
                break
        return found

    def within_projects(self, jql: str) -> str:
        """``jql`` limited to the allowed projects, without its own order."""
        return f"project in ({', '.join(self.projects)}) AND ({without_order(jql)})"

    def search(self, jql: str, fields: tuple[str, ...] = FIELDS, *, history: bool = True, limit: int = MAX_ISSUES) -> Iterator[dict[str, Any]]:
        start = 0
        while start < limit:
            page = self._call("POST", "/rest/api/2/search", body={
                "jql": f"{self.within_projects(jql)} ORDER BY key ASC", "startAt": start, "maxResults": min(PAGE, limit - start), "fields": list(fields),
                "validateQuery": False, **({"expand": ["changelog"]} if history else {})})
            rows = page.get("issues") if isinstance(page, dict) else None
            if not isinstance(rows, list):
                raise RemoteError("jira_invalid", "Jira returned an answer DIA doesn't understand.")
            for row in rows:
                # The query limits the projects already; a key outside them is never trusted.
                if isinstance(row, dict) and str(row.get("key", "")).rpartition("-")[0] in self.projects:
                    yield row
            start += len(rows)
            if not rows or start >= int(page.get("total") or 0):
                return

    def issue(self, key: str, fields: tuple[str, ...]) -> dict[str, Any]:
        self._own(key)
        return self._object(f"/rest/api/2/issue/{quote(key, safe='')}", {"fields": ",".join(fields)})

    # ---- the only write ----------------------------------------------------------------------------------------------

    def assign(self, key: str, name: str) -> None:
        self._own(key)
        self._call("PUT", f"/rest/api/2/issue/{quote(key, safe='')}/assignee", body={"name": name})

    def _own(self, key: str) -> None:
        if key.rpartition("-")[0] not in self.projects:
            raise RemoteError("jira_project", f"{key} is not in a Jira project that DIA may use here.")


def without_order(jql: str) -> str:
    """The query without its ORDER BY, which is only allowed at the end. Words inside quotes are left alone."""
    quoted, lowered = "", jql.lower()
    for index, character in enumerate(jql):
        if quoted:
            quoted = "" if character == quoted and jql[index - 1] != "\\" else quoted
        elif character in "\"'":
            quoted = character
        elif lowered.startswith("order", index) and (index == 0 or not (jql[index - 1].isalnum() or jql[index - 1] == "_")) \
                and lowered[index + 5:].lstrip().startswith("by") and lowered[index + 5:index + 6].isspace():
            return jql[:index].strip() or "key is not EMPTY"
    return jql.strip() or "key is not EMPTY"


def balanced(jql: str) -> bool:
    """Whether the brackets and quotes close, so a query cannot step out of the brackets that limit its projects."""
    depth, quoted, escaped = 0, "", False
    for character in jql:
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quoted:
                quoted = ""
        elif character in "\"'":
            quoted = character
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0 and not quoted
