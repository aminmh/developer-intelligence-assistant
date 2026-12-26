"""The Jira of one project: address, allowed Jira projects and the encrypted token of the shared account.

The token is encrypted for this project and this address, so after a change of the address it can't be sent to the new
server. No function here returns it to a caller outside ``client_for``.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from infra.app_secrets import app_key, decrypt, encrypt
from infra.public_https import RemoteError, Transport, checked_address
from planning.jira.client import JiraClient
from planning.store import PlanningStore, insert, now_iso

PROJECT_KEY = re.compile(r"[A-Z][A-Z0-9_]{1,19}")
MAX_PROJECTS = 20
POINT_NAMES = ("story points", "story point estimate")


def private_allowed() -> bool:
    """Set on an install inside the company network. A public server leaves it off."""
    return os.environ.get("PLANNING_ALLOW_PRIVATE_HOSTS") == "1"


def normalize_address(value: str) -> str:
    parts = urlsplit(value.strip().rstrip("/"))
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("Enter the address of Jira as https://…, without a user name, password or query.")
    checked_address(parts.hostname, parts.port or 443, private=private_allowed())
    return urlunsplit(("https", parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def _purpose(project_id: str, base_url: str) -> str:
    return f"planning:jira:{project_id}:{base_url}"


def project_keys(values: list[str]) -> list[str]:
    keys = list(dict.fromkeys(value.strip().upper() for value in values if value.strip()))
    if not keys or len(keys) > MAX_PROJECTS or not all(PROJECT_KEY.fullmatch(key) for key in keys):
        raise ValueError(f"Name 1 to {MAX_PROJECTS} Jira projects by their key, such as SHOP.")
    return keys


def read(store: PlanningStore, project_id: str) -> dict[str, Any] | None:
    """The connection as people may see it."""
    row = next(iter(store.rows("planning_jira", project_id)), None)
    if row is None:
        return None
    return {key: row[key] for key in ("base_url", "username", "last_sync_at", "last_error", "left_out", "updated_by", "updated_at")} | {
        "project_keys": json.loads(row["project_keys_json"]), "fields": json.loads(row["fields_json"])}


def save(store: PlanningStore, project_id: str, *, base_url: str, username: str, token: str, keys: list[str], actor: str) -> None:
    base_url, keys = normalize_address(base_url), project_keys(keys)
    key = app_key(store.path.parent)
    if key is None:
        raise ValueError("The token can't be encrypted. Set APP_SECRETS_KEY in api/.env and restart DIA.")
    with store.connect() as db:
        old = db.execute("SELECT * FROM planning_jira WHERE project_id=?", (project_id,)).fetchone()
        same = old is not None and old["base_url"] == base_url
        if not token and not (same and old["username"] == username):
            raise ValueError("Enter the token of the shared account.")
        moved = old is not None and not same
        db.execute("DELETE FROM planning_jira WHERE project_id=?", (project_id,))
        if moved:  # another Jira: nothing read from the old one applies
            _forget(db, project_id)
        insert(db, "planning_jira", {
            "project_id": project_id, "base_url": base_url, "username": username, "project_keys_json": json.dumps(keys),
            "token_enc": encrypt(key, token, _purpose(project_id, base_url)) if token else old["token_enc"], "updated_by": actor, "updated_at": now_iso()})


def _forget(db: Any, project_id: str) -> None:
    for table in ("planning_jira_links", "planning_jira_issues", "planning_jira_sprints", "planning_people", "planning_next_tasks", "planning_merges"):
        db.execute(f"DELETE FROM {table} WHERE project_id=?", (project_id,))


def delete(store: PlanningStore, project_id: str) -> None:
    with store.connect() as db:
        if not db.execute("DELETE FROM planning_jira WHERE project_id=?", (project_id,)).rowcount:
            raise KeyError(project_id)
        _forget(db, project_id)


def client_for(store: PlanningStore, project_id: str, *, send: Transport | None = None) -> JiraClient:
    row = next(iter(store.rows("planning_jira", project_id)), None)
    if row is None:
        raise RemoteError("jira_not_connected", "No Jira is connected to this project.")
    key = app_key(store.path.parent)
    token = decrypt(key, row["token_enc"], _purpose(project_id, row["base_url"])) if key else None
    if token is None:
        raise RemoteError("jira_token_unreadable", "The saved Jira token can no longer be read. An admin has to enter it again.")
    return JiraClient(row["base_url"], token, username=row["username"], projects=json.loads(row["project_keys_json"]), send=send, private=private_allowed())


def find_fields(fields: list[dict[str, Any]]) -> dict[str, str | None]:
    """The ids of the custom fields for the epic and the story points."""
    def custom(suffix: str) -> str | None:
        return next((str(row["id"]) for row in fields if str((row.get("schema") or {}).get("custom") or "").endswith(suffix)), None)
    points = [str(row["id"]) for row in fields if str(row.get("name") or "").strip().lower() in POINT_NAMES and (row.get("schema") or {}).get("type") == "number"]
    return {"epic": custom(":gh-epic-link"), "points": points[0] if points else None}


def check(store: PlanningStore, project_id: str, *, send: Transport | None = None) -> list[dict[str, str]]:
    """Try each read the sync needs and say what works. Nothing is written to Jira or stored."""
    client = client_for(store, project_id, send=send)
    steps: list[dict[str, str]] = []

    def step(name: str, work) -> Any:
        try:
            found, text = work()
            steps.append({"step": name, "state": "passed", "detail": text})
            return found
        except RemoteError as exc:
            steps.append({"step": name, "state": "failed", "detail": str(exc)})
            return None

    def server():
        found = client.server()
        return found, f"Jira {found.get('version') or 'of an unknown version'} ({found.get('deploymentType') or 'Server'})."

    def account():
        found = client.account()
        return found, f"Signed in as {found.get('displayName') or found.get('name') or 'an unnamed account'}."

    def fields():
        found = find_fields(client.fields())
        return found, (f"Story points: {'found' if found['points'] else 'not found, so finished issues are counted instead'}. "
                       f"Epic link: {'found' if found['epic'] else 'not found'}.")

    def issues(key: str):
        client.project(key)
        rows = list(client.search(f"project = {key}", ("summary", "security"), history=True, limit=1))
        seen = any("changelog" in row for row in rows)
        return rows, "It can be read" + (", with its history." if seen else "." if not rows else ", but without its history, which velocity needs.")

    step("Address", server)
    if steps[-1]["state"] == "failed":
        return steps
    step("Token", account)
    if steps[-1]["state"] == "failed":
        return steps
    step("Fields", fields)
    step("Statuses", lambda: (None, f"{len(client.statuses())} statuses."))
    for key in client.projects:
        step(f"Project {key}", lambda key=key: issues(key))
    for link in store.rows("planning_jira_links", project_id):
        if link["board_id"]:
            step(f"Sprints of {link['label']}", lambda link=link: (None, _sprint_text(client.sprints(link["board_id"]))))
    return steps


def _sprint_text(rows: list[dict[str, Any]]) -> str:
    closed = [row for row in rows if row.get("state") == "closed"]
    if not closed:
        return "No closed sprints, so velocity uses two-week periods."
    dated = sum(1 for row in closed if row.get("completeDate"))
    return f"{len(closed)} closed sprints, {dated} with a completion date" + ("." if dated == len(closed) else "; the others use their planned end.")
