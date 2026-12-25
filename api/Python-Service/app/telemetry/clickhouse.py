"""The connection to the stored spans: which ClickHouse is active, and a small client to read and write it.

Any part of DIA that reads or removes stored spans uses this file. What the spans mean (request lists, summaries,
rollups, the table's schema) belongs to the Runtime module: telemetry/runtime.py, rollups.py and span_schema.py.
"""
from __future__ import annotations

import base64
import json
import os
import re
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

STORAGE_KEY = "runtime_storage"
RUNTIME_POLICY_KEY = "sampling_policy"
ROLLUP_TABLE = "runtime_span_rollups"
# Scope filter for one indexed revision: materialized columns of the span table, on its sort-key prefix.
SPAN_SCOPE = "ProjectId = {project_id:String} AND RevisionId = {revision_id:String} AND Eligible"
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")


def clickhouse_credentials(*, require_remote_strength: bool = False) -> tuple[str, str]:
    username = os.getenv("TELEMETRY_CLICKHOUSE_USER", "telemetry")
    password = os.getenv("TELEMETRY_CLICKHOUSE_PASSWORD", "")
    if not _IDENTIFIER.fullmatch(username) or not password:
        raise ValueError("Configure a valid TELEMETRY_CLICKHOUSE_USER and TELEMETRY_CLICKHOUSE_PASSWORD")
    if require_remote_strength and (len(password) < 32 or password == "telemetry-local-dev-only"):
        raise ValueError(
            "Remote ClickHouse requires a strong TELEMETRY_CLICKHOUSE_PASSWORD of at least 32 characters. "
            "Set it in api/.env, restart the API services, then retry setup."
        )
    return username, password


def clickhouse_database() -> str:
    database = os.getenv("TELEMETRY_CLICKHOUSE_DATABASE", "telemetry")
    if not _IDENTIFIER.fullmatch(database):
        raise RuntimeError("Invalid TELEMETRY_CLICKHOUSE_DATABASE configuration")
    return database


def _base_target() -> dict:
    try:
        username, _ = clickhouse_credentials()
    except ValueError:
        username = None
    return {
        "mode": "local",
        "host": None,
        "http_port": None,
        "native_port": None,
        "ssh_port": None,
        "ssh_user": None,
        "host_fingerprint": None,
        "database": clickhouse_database(),
        "username": username,
        "remote_configured": False,
        "health": "environment-configured" if os.getenv("TELEMETRY_CLICKHOUSE_URL") else "unavailable",
        "verified_at": None,
        "last_error": None,
    }


def get_storage_target(registry=None) -> dict:
    if registry is None:
        from telemetry.registry import default_registry
        registry = default_registry()
    saved = registry.get_runtime_setting(STORAGE_KEY)
    if not isinstance(saved, dict) or not isinstance(saved.get("value"), dict):
        return _base_target()
    target = {**_base_target(), **saved["value"]}
    target.pop("source_cidr", None)
    target.pop("ca_certificate", None)
    if target.get("mode") not in {"disabled", "local", "remote"}:
        return _base_target()
    target["database"] = clickhouse_database()
    target["username"] = _base_target()["username"]
    target["remote_configured"] = all(target.get(key) for key in ("host", "ssh_port", "ssh_user", "host_fingerprint"))
    if target["mode"] == "remote":
        target["http_port"] = 8123
        target["native_port"] = 9000
    return target


def clickhouse_connection(registry=None) -> dict:
    target = get_storage_target(registry)
    if target["mode"] == "disabled":
        return {"mode": "disabled", "url": "", "username": "", "password": "", "database": target["database"], "ssl_context": None}
    username, password = clickhouse_credentials()
    endpoint = (
        "http://telemetry-clickhouse-router:8123"
        if target["mode"] == "remote"
        else os.getenv("TELEMETRY_CLICKHOUSE_URL", "http://telemetry-clickhouse:8123")
    ).rstrip("/")
    return {
        "mode": target["mode"],
        "url": endpoint,
        "username": username,
        "password": password,
        "database": target["database"],
        "ssl_context": None,
    }


def runtime_sampling_policy(registry=None) -> dict:
    """Read the persisted sampling controls, bounded by pre-tail span retention."""
    if registry is None:
        from telemetry.registry import default_registry
        registry = default_registry()
    try:
        retention_hours = max(1, min(24 * 365, int(os.getenv("TELEMETRY_AGGREGATION_RETENTION_HOURS", "168"))))
    except ValueError:
        retention_hours = 168
    saved = registry.get_runtime_setting(RUNTIME_POLICY_KEY)
    value = saved["value"] if isinstance(saved, dict) and isinstance(saved.get("value"), dict) else {}
    default_window = min(24, retention_hours)
    window_hours = value.get("p95_window_hours", default_window)
    refresh_minutes = value.get("refresh_minutes", 5)
    if type(window_hours) is not int or not 1 <= window_hours <= retention_hours:
        window_hours = default_window
    if type(refresh_minutes) is not int or not 1 <= refresh_minutes <= 60:
        refresh_minutes = 5
    return {
        "p95_window_hours": window_hours,
        "refresh_minutes": refresh_minutes,
        "aggregation_retention_hours": retention_hours,
        "updated_at": saved.get("updated_at") if isinstance(saved, dict) else None,
    }


class ClickHouse:
    """The active ClickHouse target, its span tables and the window the reports cover."""

    def __init__(self) -> None:
        configured = clickhouse_connection()
        self.url = configured["url"]
        parsed = urlsplit(self.url) if self.url else None
        if parsed and (parsed.scheme not in {"http", "https"} or not parsed.hostname
                       or parsed.username or parsed.password or parsed.query or parsed.fragment):
            self.url = ""
        self.user = configured["username"]
        self.password = configured["password"]
        self.database = configured["database"]
        self.ssl_context = configured["ssl_context"]
        self.table = os.getenv("TELEMETRY_CLICKHOUSE_FULL_TABLE", "otel_spans_full")
        self.trace_table = os.getenv("TELEMETRY_CLICKHOUSE_TABLE", "otel_traces")
        self.profile_table = os.getenv("TELEMETRY_PROFILE_TABLE", "otel_profiles")
        self.window_hours = runtime_sampling_policy()["p95_window_hours"]
        if (not _IDENTIFIER.fullmatch(self.database) or not _IDENTIFIER.fullmatch(self.table)
                or not _IDENTIFIER.fullmatch(self.profile_table)):
            raise ValueError("Invalid ClickHouse telemetry table configuration")

    @property
    def configured(self) -> bool:
        return bool(self.url)

    def rows(self, sql: str, project_id: str, revision_id: str, extra_parameters: dict[str, str] | None = None) -> list[dict]:
        parameters = urlencode({"param_project_id": project_id, "param_revision_id": revision_id, **(extra_parameters or {})})
        url = f"{self.url}/?{parameters}"
        token = base64.b64encode(f"{self.user}:{self.password}".encode()).decode("ascii")
        request = Request(
            url,
            data=(sql.rstrip() + " FORMAT JSONEachRow").encode("utf-8"),
            headers={"Authorization": f"Basic {token}", "Content-Type": "text/plain"},
            method="POST",
        )
        with urlopen(request, timeout=5, context=self.ssl_context) as response:
            return [json.loads(line) for line in response.read().decode("utf-8").splitlines() if line]

    def unscoped_rows(self, sql: str) -> list[dict]:
        if not self.configured:
            raise RuntimeError("ClickHouse is not configured")
        token = base64.b64encode(f"{self.user}:{self.password}".encode()).decode("ascii")
        request = Request(
            f"{self.url}/",
            data=(sql.rstrip() + " FORMAT JSONEachRow").encode("utf-8"),
            headers={"Authorization": f"Basic {token}", "Content-Type": "text/plain"},
            method="POST",
        )
        with urlopen(request, timeout=10) as response:
            return [json.loads(line) for line in response.read().decode("utf-8").splitlines() if line]

    def execute(
        self,
        sql: str,
        body: bytes | None = None,
        extra_parameters: dict[str, str] | None = None,
        timeout: int = 15,
    ) -> None:
        if not self.configured:
            raise RuntimeError("ClickHouse is not configured")
        token = base64.b64encode(f"{self.user}:{self.password}".encode()).decode("ascii")
        query = urlencode({"database": self.database, **(extra_parameters or {}), **({"query": sql} if body is not None else {})})
        request = Request(
            f"{self.url}/?{query}",
            data=body if body is not None else sql.encode("utf-8"),
            headers={"Authorization": f"Basic {token}", "Content-Type": "text/plain"},
            method="POST",
        )
        with urlopen(request, timeout=timeout) as response:
            response.read()
