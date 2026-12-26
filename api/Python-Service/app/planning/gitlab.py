"""Merged merge requests of the linked GitLab repositories (.archcore/planning/planning.spec.md clauses 23, 27-28, F2).

A webhook only says that something changed: what counts is what GitLab answers here. E-mail addresses of commits are
used to find the author on the team list and are not stored.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import re
from typing import Any
from urllib.parse import quote, urlencode

from infra.app_secrets import app_key, decrypt, encrypt
from infra.public_https import RemoteError, Transport, transport
from planning.store import Conflict, PlanningStore, new_id, now_iso
from planning.values import JIRA_KEY

PAGE, MAX_PAGES = 100, 10
OVERLAP = timedelta(minutes=30)
# Merging one of these moves finished work along; it is nobody's task.
_LONG_LIVED = re.compile(r"(main|master|develop|development|staging|production|release([/.-].*)?|hotfix-release.*)", re.I)


def _private_allowed() -> bool:
    """The Git sources have their own switch; a GitLab that they may reach is fine here too."""
    from planning.jira.connection import private_allowed

    return private_allowed() or os.environ.get("GIT_SOURCE_ALLOW_PRIVATE_HOSTS") == "1"


class GitLabClient:
    def __init__(self, url: str, token: str, *, send: Transport | None = None):
        from telemetry.git_source import parse_remote

        remote = parse_remote(url)
        self._base = f"https://{remote.host}{f':{remote.port}' if remote.port and remote.transport == 'https' else ''}/api/v4/projects/{quote(remote.path, safe='')}"
        self._token, self._send = token, send or transport(private=_private_allowed())

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        answer = self._send("GET", f"{self._base}{path}" + (f"?{urlencode(params)}" if params else ""), {"PRIVATE-TOKEN": self._token}, None)
        if answer.status in (401, 403):
            raise RemoteError("gitlab_credentials", "GitLab refused the token. It needs the read_api scope and access to the repository.")
        if answer.status == 404:
            raise RemoteError("gitlab_not_found", "GitLab doesn't have this repository, or the token can't see it.")
        if answer.status == 429:
            raise RemoteError("gitlab_busy", "GitLab is limiting requests. The next check continues.")
        if answer.status != 200 or answer.data is None:
            raise RemoteError("gitlab_invalid", f"GitLab answered in a way DIA doesn't understand ({answer.status}).")
        return answer.data

    def _pages(self, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for page in range(1, MAX_PAGES + 1):
            rows = self._get(path, params | {"per_page": PAGE, "page": page})
            found += [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
            if not isinstance(rows, list) or len(rows) < PAGE:
                break
        return found

    def check(self) -> None:
        self._get("/merge_requests", {"per_page": 1})

    def merged_since(self, since: datetime) -> list[dict[str, Any]]:
        return self._pages("/merge_requests", {"state": "merged", "updated_after": since.isoformat(timespec="seconds"), "order_by": "updated_at", "sort": "asc"})

    def merge_request(self, iid: int) -> dict[str, Any]:
        found = self._get(f"/merge_requests/{int(iid)}")
        if not isinstance(found, dict):
            raise RemoteError("gitlab_invalid", "GitLab answered in a way DIA doesn't understand.")
        return found

    def commit_emails(self, iid: int) -> set[str]:
        return {str(row.get("author_email") or "").strip().lower() for row in self._pages(f"/merge_requests/{int(iid)}/commits", {})} - {""}

    def discussions(self, iid: int) -> list[dict[str, Any]]:
        return self._pages(f"/merge_requests/{int(iid)}/discussions", {})

    def changed_lines(self, iid: int) -> int:
        """Added and removed lines. GitLab leaves the text of a very large file out, so such a file counts as nothing."""
        return sum(line[:1] in ("+", "-") for row in self._pages(f"/merge_requests/{int(iid)}/diffs", {}) for line in str(row.get("diff") or "").splitlines())


def _purpose(project_id: str, repository: str) -> str:
    return f"planning:gitlab:{project_id}:{repository}"


def _git_source(project_id: str) -> dict[str, Any] | None:
    from telemetry.registry import default_registry

    rows = [row for row in default_registry().list_git_sources() if row["project_id"] == project_id]
    return max(rows, key=lambda row: row["updated_at"] or "") if rows else None


def link(store: PlanningStore, project_id: str, *, source_project_id: str | None, url: str, token: str, actor: str, send: Transport | None = None) -> dict[str, Any]:
    """Link a repository after reading from it once. The web server checked that the caller administers both projects."""
    from telemetry.git_source import parse_remote

    if source_project_id:
        source = _git_source(source_project_id)
        if source is None:
            raise ValueError("This project has no Git source. Enter the address and a token instead.")
        url = source["remote_url"] or source["repository"]
    remote = parse_remote(url)
    if remote.host == "github.com":
        raise ValueError("Next tasks follow merges on GitLab. GitHub is not supported here yet.")
    row = {"repository_id": new_id("prp"), "project_id": project_id, "repository": remote.identity, "url": url, "source_project_id": source_project_id, "token_enc": None,
           "since": now_iso(), "created_by": actor, "created_at": now_iso()}
    if any(other["repository"] == remote.identity for other in store.rows("planning_repositories", project_id)):
        raise Conflict("This repository is linked already.")
    if not source_project_id:
        key = app_key(store.path.parent)
        if key is None:
            raise ValueError("The token can't be encrypted. Set APP_SECRETS_KEY in api/.env and restart DIA.")
        if not token:
            raise ValueError("Enter a GitLab token with the read_api scope.")
        row["token_enc"] = encrypt(key, token, _purpose(project_id, remote.identity))
    client_for(store, row, send=send).check()
    return store.insert("planning_repositories", row)


def client_for(store: PlanningStore, row: dict[str, Any], *, send: Transport | None = None) -> GitLabClient:
    return GitLabClient(row["url"], _token(store, row), send=send)


def _token(store: PlanningStore, row: dict[str, Any]) -> str:
    if row["token_enc"]:
        key = app_key(store.path.parent)
        token = decrypt(key, row["token_enc"], _purpose(row["project_id"], row["repository"])) if key else None
        if token is None:
            raise RemoteError("gitlab_token_unreadable", "The saved GitLab token can no longer be read. Remove the repository and link it again.")
        return token
    from telemetry.connector_tokens import GIT, ConnectorTokens, TokenUnreadable
    from telemetry.registry import default_registry
    from telemetry.git_source import parse_remote

    source = _git_source(row["source_project_id"])
    # The project may point to another repository by now; its token is only for that one.
    if source is None or parse_remote(source["remote_url"] or source["repository"]).identity != row["repository"]:
        raise RemoteError("gitlab_source_gone", "The project no longer uses this repository. Remove it here and link it again.")
    try:
        token = ConnectorTokens(default_registry(), GIT).read(source["credential_id"])
    except TokenUnreadable as exc:
        raise RemoteError("gitlab_token_unreadable", str(exc)) from exc
    if token is None:
        raise RemoteError("gitlab_no_token", "DIA's server doesn't hold the token of this project, because it is kept on someone's computer. Enter the address and a token instead.")
    return token


def usable(merge: dict[str, Any], since: str) -> bool:
    """A finished piece of work that was merged after the repository was linked."""
    at = utc(merge.get("merged_at"))
    return merge.get("state") == "merged" and bool(at) and at >= since and not _LONG_LIVED.fullmatch(str(merge.get("source_branch") or ""))


def utc(value: Any) -> str:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    except ValueError:
        return ""


def describe(merge: dict[str, Any], jira_projects: list[str]) -> dict[str, Any]:
    """What is stored of a merge request: no description and no address."""
    author = merge.get("author") or {}
    named = " ".join(str(merge.get(field) or "") for field in ("title", "source_branch", "description")).upper()
    keys = [key for key in dict.fromkeys(JIRA_KEY.findall(named)) if key.rpartition("-")[0] in jira_projects]
    url = str(merge.get("web_url") or "")
    return {"iid": int(merge["iid"]), "title": str(merge.get("title") or "")[:300], "url": url if url.startswith("https://") else "", "author": str(author.get("name") or "")[:200],
            "author_username": str(author.get("username") or "")[:200], "merged_at": utc(merge.get("merged_at")), "keys": keys[:20]}


def person_for(people: list[dict[str, Any]], merge: dict[str, Any], emails: set[str]) -> dict[str, Any] | None:
    """The author on the team list: by the GitLab name an operator confirmed, the same user name or full name as in Jira,
    or a commit address. More than one match is no match (F5)."""
    username, name = merge["author_username"].lower(), merge["author"].casefold()
    for test in (lambda row: (row["git_username"] or "").lower() == username, lambda row: row["jira_name"].lower() == username,
                 lambda row: row["display"].casefold() == name, lambda row: row["email"] in emails):
        found = [row for row in people if test(row)] if username else []
        if found:
            return found[0] if len(found) == 1 else None
    return None
