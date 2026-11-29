"""Per-project Sentry connections: where to read, never the token
(.archcore/runtime-telemetry/sentry-runtime-evidence.spec.md clauses 1–3)."""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

MAX_URL_CHARS = 2_048
_SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,99}")


class SentryError(RuntimeError):
    """A safe-to-display Sentry connection or import error with a stable code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def private_hosts_allowed() -> bool:
    return os.environ.get("SENTRY_ALLOW_PRIVATE_HOSTS") == "1"


def check_host(hostname: str, port: int | None = None) -> None:
    """Refuse hosts that resolve to loopback or link-local addresses, and to private ones unless allowed."""
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(hostname, port or 443, type=socket.SOCK_STREAM)}
    except OSError as exc:
        raise SentryError("sentry_host_unresolved", "The Sentry host could not be resolved.") from exc
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
        if (ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved
                or (not ip.is_global and not private_hosts_allowed())):
            raise SentryError("sentry_host_blocked",
                              "That Sentry host resolves to a private or local address and is not allowed.")


def normalize_base_url(value: Any) -> str:
    """``https://sentry.io`` or a self-hosted origin; HTTP only when private hosts are allowed (clause 2)."""
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > MAX_URL_CHARS:
        raise SentryError("sentry_url_invalid", "Enter a valid Sentry URL.")
    parsed = urlsplit(value.strip().rstrip("/"))
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise SentryError("sentry_url_invalid", "Use a Sentry URL without credentials, query parameters or fragments.")
    if parsed.scheme != "https" and not private_hosts_allowed():
        raise SentryError("sentry_url_insecure", "Sentry must be reached over HTTPS.")
    check_host(parsed.hostname.lower().rstrip("."), parsed.port)
    return urlunsplit((parsed.scheme, parsed.netloc.lower(), parsed.path.rstrip("/"), "", ""))


def _slug(value: Any, what: str) -> str:
    if not isinstance(value, str) or not _SLUG.fullmatch(value.strip()):
        raise SentryError("sentry_slug_invalid", f"Enter the Sentry {what} slug (lowercase letters, digits, - or _).")
    return value.strip()


def store_path() -> Path:
    from infra.settings import settings

    root = Path(os.environ.get("TELEMETRY_SNAPSHOT_ROOT") or Path(settings.workspace_root).parent / "snapshots")
    root.mkdir(parents=True, exist_ok=True)
    return root / "sentry.sqlite"


class SentryConnectionStore:
    """Base URL, organization, project and credential id per app project (clause 1)."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else store_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS sentry_connections (
                project_id TEXT PRIMARY KEY, base_url TEXT NOT NULL, organization TEXT NOT NULL,
                sentry_project TEXT NOT NULL, credential_id TEXT NOT NULL, updated_at TEXT NOT NULL)""")
            columns = {row[1] for row in db.execute("PRAGMA table_info(sentry_connections)")}
            if "traces_sample_rate" not in columns:
                db.execute("ALTER TABLE sentry_connections ADD COLUMN traces_sample_rate REAL")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def get(self, project_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM sentry_connections WHERE project_id=?", (project_id,)).fetchone()
        return {key: row[key] for key in row.keys() if key != "project_id"} if row else None

    def save(self, project_id: str, value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise SentryError("sentry_connection_invalid", "Sentry connection settings are invalid.")
        if set(value) - {"base_url", "organization", "sentry_project", "credential_id", "traces_sample_rate"}:
            raise SentryError("sentry_connection_invalid", "Sentry connections hold no token or other settings.")
        base_url = normalize_base_url(value.get("base_url") or "https://sentry.io")
        organization = _slug(value.get("organization"), "organization")
        sentry_project = _slug(value.get("sentry_project"), "project")
        try:
            credential_id = str(UUID(str(value.get("credential_id"))))
        except (ValueError, TypeError) as exc:
            raise SentryError("sentry_credential_invalid", "The Sentry credential identity is invalid.") from exc
        rate = value.get("traces_sample_rate")
        if rate in (None, ""):
            rate = None
        elif isinstance(rate, bool) or not isinstance(rate, (int, float)) or not 0 < float(rate) <= 1:
            raise SentryError("sentry_sample_rate_invalid",
                              "The traces sample rate must be a number above 0 and at most 1, like the SDK's traces_sample_rate.")
        with self._connect() as db:
            db.execute("""INSERT INTO sentry_connections (project_id, base_url, organization, sentry_project,
                credential_id, traces_sample_rate, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                base_url=excluded.base_url, organization=excluded.organization,
                sentry_project=excluded.sentry_project, credential_id=excluded.credential_id,
                traces_sample_rate=excluded.traces_sample_rate, updated_at=excluded.updated_at""",
                       (project_id, base_url, organization, sentry_project, credential_id,
                        None if rate is None else float(rate), datetime.now(timezone.utc).isoformat()))
        return self.get(project_id) or {}

    def all(self) -> list[dict[str, str]]:
        """Project and credential id of every connection, for the scheduled sync."""
        with self._connect() as db:
            rows = db.execute("SELECT project_id, credential_id FROM sentry_connections ORDER BY project_id").fetchall()
        return [{"project_id": row["project_id"], "credential_id": row["credential_id"]} for row in rows]

    def delete(self, project_id: str) -> bool:
        with self._connect() as db:
            return db.execute("DELETE FROM sentry_connections WHERE project_id=?", (project_id,)).rowcount > 0
