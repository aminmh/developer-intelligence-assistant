"""Saved live targets of a project, and the checks every request to one goes through.

Benchmarks, live checks and replay send HTTP to an address a developer typed in. These checks keep such an address
from reaching private networks, link-local metadata services and Developer Assistant's own services.
"""
from __future__ import annotations

from hashlib import sha256
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import ssl
from typing import Any
from urllib.parse import urlsplit

LOCAL_DOCKER_HOST = "host.docker.internal"
# Ports of this application's own services on the Docker host: the credential helper, analyzer
# worker / telemetry ingress, MinIO, Qdrant, Neo4j, the collector, Keycloak and Outline.
DEFAULT_BLOCKED_HOST_PORTS = frozenset({47831, 9443, 1080, 9000, 9001, 6333, 6334, 7474, 7687,
                                        24318, 8180, 18081, 3020, 9002, 8123})
_ROUTE_PARAM = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\??\}")
_HOST_OVERRIDE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$")


class PerformanceError(ValueError):
    """A live target or a request to it is invalid or unavailable; the message is safe to show."""


def _blocked_host_ports() -> frozenset[int]:
    extra = os.environ.get("PERFORMANCE_BLOCKED_HOST_PORTS", "")
    ports = {int(value) for value in re.findall(r"\d{1,5}", extra)}
    return DEFAULT_BLOCKED_HOST_PORTS | ports


def validate_origin(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 512:
        raise PerformanceError("Enter a valid HTTP or HTTPS target origin.")
    parsed = urlsplit(value.strip())
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
        raise PerformanceError("Target must be an HTTP or HTTPS origin without credentials, path, query, or fragment.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise PerformanceError("Target port is invalid.") from exc
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "::1"}:
        host = LOCAL_DOCKER_HOST
    if host == LOCAL_DOCKER_HOST:
        if deployment_mode() != "developer":
            raise PerformanceError("Local Docker targets are only available in Developer Mode. Use a public HTTPS target.")
        effective_port = port or (443 if parsed.scheme == "https" else 80)
        if effective_port in _blocked_host_ports():
            raise PerformanceError(f"Port {effective_port} belongs to a Developer Assistant service. Use the port your application publishes.")
    elif host.endswith((".localhost", ".local", ".internal")):
        raise PerformanceError("Use a public target host or host.docker.internal for a local Docker target.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        raise PerformanceError("Private and link-local IP targets are not allowed; use host.docker.internal for local Docker.")
    return f"{parsed.scheme.lower()}://{host}{':' + str(port) if port else ''}"


def is_local_origin(origin: str) -> bool:
    return urlsplit(origin).hostname == LOCAL_DOCKER_HOST


def validate_host_override(value: Any, origin: str) -> str | None:
    """The host name a local Docker app routes on (Traefik, nginx, tenant-by-host apps), sent as Host and SNI.

    Only a local Docker target takes one: its origin stays host.docker.internal, which is where the connection goes.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str) or not _HOST_OVERRIDE.fullmatch(value.strip().lower()):
        raise PerformanceError("The host override must be a host name such as app.example.localhost, without scheme, port or path.")
    if not is_local_origin(origin):
        raise PerformanceError("A host override only applies to a local Docker target (host.docker.internal).")
    return value.strip().lower()


def _local_docker_address() -> str:
    try:
        return socket.gethostbyname(LOCAL_DOCKER_HOST)
    except OSError as exc:
        raise PerformanceError(f"{LOCAL_DOCKER_HOST} could not be resolved from the API service. "
                               "Check that the API container can reach the Docker host.") from exc


def request_target(origin: str, host_override: str | None = None) -> tuple[str, str | None]:
    """The origin requests are addressed to and the address they connect to.

    Without an override that is the validated origin and its pinned DNS answer. With one, requests carry the override
    as host name (Host header, SNI, tenant routing) while the connection goes to host.docker.internal.
    """
    if not host_override:
        return origin, _validate_resolved_target(origin)
    if not is_local_origin(origin):
        raise PerformanceError("A host override only applies to a local Docker target (host.docker.internal).")
    parts = urlsplit(origin)
    # A default port stays out of the URL: k6 would put it in the Host header, which a browser never does.
    port = parts.port if parts.port and parts.port != (443 if parts.scheme == "https" else 80) else None
    return f"{parts.scheme}://{host_override}{':' + str(port) if port else ''}", _local_docker_address()


def _validate_resolved_target(origin: str) -> str | None:
    host = urlsplit(origin).hostname or ""
    if host == LOCAL_DOCKER_HOST:
        return None
    try:
        addresses = socket.getaddrinfo(host, urlsplit(origin).port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise PerformanceError("The target host could not be resolved. Check the origin and retry.") from exc
    if not addresses:
        raise PerformanceError("The target host did not resolve to an address.")
    resolved: list[str] = []
    for address in addresses:
        try:
            parsed_address = ipaddress.ip_address(address[4][0])
        except ValueError as exc:
            raise PerformanceError("The target resolved to an invalid network address.") from exc
        if not parsed_address.is_global:
            raise PerformanceError("The target resolves to a private or link-local address. Use host.docker.internal for local Docker.")
        resolved.append(str(parsed_address))
    return resolved[0]


def validate_route(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 2048 or not value.startswith("/") or value.startswith("//"):
        raise PerformanceError("Each selected route must be a relative path beginning with one slash.")
    if any(ch in value for ch in "\r\n\\") or any(ord(ch) < 32 for ch in value) or re.search(r"(?i)(?:^|/)\.\.(?:/|$)", value):
        raise PerformanceError("Selected routes cannot contain control characters or parent path segments.")
    if "{" in value or "}" in value:
        raise PerformanceError(f"Fill in the route parameters of {value[:120]} before running it.")
    return value


def route_parameters(template: str) -> list[str]:
    return list(dict.fromkeys(_ROUTE_PARAM.findall(template)))


def fill_route(template: str, values: dict[str, Any]) -> str:
    """Replace {param} segments of a route template with URL-safe values."""
    def substitute(match: re.Match) -> str:
        value = values.get(match.group(1))
        if not isinstance(value, (str, int)) or str(value) == "":
            if match.group(0).endswith("?}"):
                return ""
            raise PerformanceError(f"Enter a value for {{{match.group(1)}}} in {template[:120]}.")
        text = str(value)
        if len(text) > 200 or not re.fullmatch(r"[A-Za-z0-9._~@:!$&'()*+,;=%-]+", text):
            raise PerformanceError(f"The value for {{{match.group(1)}}} must be one URL path segment.")
        return text
    filled = _ROUTE_PARAM.sub(substitute, template)
    filled = re.sub(r"/{2,}", "/", filled)
    if len(filled) > 1:
        # A slash the route itself ends with is part of its path: without it a trailing-slash route answers 301.
        keep_slash = template.endswith("/")
        filled = (filled.rstrip("/") + "/") if keep_slash else (filled.rstrip("/") or "/")
    return validate_route(filled)


def replay_user_key(user_id: str) -> str:
    """The run-store key that marks this user's running replays; a live assessment part waits for them."""
    return f"replay:user:{sha256(user_id.encode('utf-8')).hexdigest()}"


def deployment_mode() -> str:
    """Return the explicit application deployment mode, failing closed on unknown values."""
    value = os.environ.get("APP_DEPLOYMENT_MODE", "developer").strip().lower()
    return value if value in {"developer", "production"} else "invalid"


class PinnedHTTPS(http.client.HTTPSConnection):
    """HTTPS to a pinned address with SNI and certificate checks for the original host name."""

    def __init__(self, host: str, port: int, address: str, timeout: float):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._address = address

    def connect(self) -> None:
        sock = socket.create_connection((self._address, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class LiveTargetStore:
    """The targets a developer saved per project, in the assessment store's file. No credentials are kept."""

    def __init__(self, path: Path | None = None):
        from data_admin.paths import code_quality_store

        self.path = path or code_quality_store()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            table = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='performance_targets'").fetchone()
            if table and "project_id" not in table["sql"]:
                # The first version allowed one target per user and origin with no project scope.
                db.execute("ALTER TABLE performance_targets RENAME TO performance_targets_v1")
            db.execute("""CREATE TABLE IF NOT EXISTS performance_targets (
                target_id TEXT PRIMARY KEY, user_key TEXT NOT NULL, project_id TEXT NOT NULL, name TEXT NOT NULL,
                origin TEXT NOT NULL, config_json TEXT NOT NULL, updated_at TEXT NOT NULL,
                UNIQUE(user_key, project_id, name))""")
            if table and "project_id" not in table["sql"]:
                db.execute("""INSERT OR IGNORE INTO performance_targets
                    (target_id, user_key, project_id, name, origin, config_json, updated_at)
                    SELECT target_id, user_key, '', origin, origin, config_json, updated_at FROM performance_targets_v1""")
                db.execute("DROP TABLE performance_targets_v1")
            db.execute("CREATE INDEX IF NOT EXISTS performance_targets_scope ON performance_targets(user_key, project_id)")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _user_key(user_id: str) -> str:
        return sha256(user_id.encode("utf-8")).hexdigest()

    @staticmethod
    def _target(row: sqlite3.Row) -> dict:
        config = json.loads(row["config_json"])
        config.setdefault("executor", "constant_vus")
        config.setdefault("think_time_ms", 100)
        config.setdefault("warmup_seconds", 0)
        config.setdefault("thresholds", {})
        config.setdefault("route_params", {})
        config.setdefault("disposable", False)
        config.setdefault("reset_path", None)
        config.setdefault("browser_hosts", [])
        config.setdefault("browser_pages", [])
        config.setdefault("ownership", None)
        config.setdefault("health_path", None)
        config.setdefault("revision_check", None)
        config.setdefault("host_override", None)
        return {**config, "target_id": row["target_id"], "project_id": row["project_id"], "name": row["name"],
                "origin": row["origin"], "updated_at": row["updated_at"], "unassigned": row["project_id"] == ""}

    def targets(self, user_id: str, project_id: str) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM performance_targets WHERE user_key=? AND project_id IN (?, '') "
                              "ORDER BY project_id='' , name COLLATE NOCASE", (self._user_key(user_id), project_id)).fetchall()
        return [self._target(row) for row in rows]

    def get_target(self, user_id: str, project_id: str, target_id: str) -> dict | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM performance_targets WHERE user_key=? AND target_id=? AND project_id IN (?, '')",
                             (self._user_key(user_id), target_id, project_id)).fetchone()
        return self._target(row) if row else None

    def delete_target(self, user_id: str, project_id: str, target_id: str) -> bool:
        with self._connect() as db:
            result = db.execute("DELETE FROM performance_targets WHERE user_key=? AND target_id=? AND project_id IN (?, '')",
                                (self._user_key(user_id), target_id, project_id))
        return result.rowcount > 0
