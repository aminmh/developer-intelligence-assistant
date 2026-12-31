"""Finds recorded requests that performed badly and raises an alert for each
(.archcore/runtime-telemetry/runtime-performance-alerts.spec.md).

Spans go from the Collector straight to ClickHouse, so nothing tells the API about a new request: a thread looks
every SCAN_SECONDS. It has its own thread because the timed work of the modules waits while a revision is indexed.

ClickHouse has little memory on a developer's computer and trace inserts come first. A scan therefore reads the
server spans of the last minutes, and database spans only for requests it has not checked yet. Each query has its own
small limits, and a scan that fails makes the next ones wait longer.
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
import json
import logging
import re
import threading
import time
from typing import Any, Callable
from urllib.error import HTTPError

logger = logging.getLogger(__name__)

SETTINGS_KEY = "runtime_alerts"
# name -> (default, lowest, highest)
LIMITS = {
    "request_ms": (1000, 50, 600_000),
    "query_ms": (200, 5, 600_000),
    "repeated_queries": (10, 3, 10_000),
    "memory_mb": (128, 8, 65_536),
    "quiet_minutes": (30, 1, 1440),
}
SCAN_SECONDS = 15.0
LOOKBACK_MINUTES = 10
SETTLE_SECONDS = 10      # the spans of one request can reach ClickHouse in more than one batch
MAX_REQUESTS_PER_SCAN = 500
MAX_CHECKED = 5000
MAX_ALERTS_PER_SCAN = 3
MAX_GROUPS_PER_REQUEST = 20
FIRST_PAUSE_SECONDS, LONGEST_PAUSE_SECONDS = 60.0, 600.0
QUERY_LIMITS = "SETTINGS max_memory_usage = 67108864, max_threads = 1, max_execution_time = 3, max_query_size = 1048576"
_TRACE_ID = re.compile(r"[0-9a-f]{32}")


# --- settings -----------------------------------------------------------------------------------------------------------

def _registry(registry=None):
    if registry is None:
        from telemetry.registry import default_registry
        registry = default_registry()
    return registry


def _clean(value: Any) -> dict:
    value = value if isinstance(value, dict) else {}
    clean: dict[str, Any] = {"enabled": value.get("enabled") is True}
    for name, (default, lowest, highest) in LIMITS.items():
        saved = value.get(name)
        clean[name] = saved if type(saved) is int and lowest <= saved <= highest else default
    enabled_at = value.get("enabled_at")
    clean["enabled_at"] = float(enabled_at) if clean["enabled"] and isinstance(enabled_at, (int, float)) else None
    return clean


def alert_settings(registry=None) -> dict:
    saved = _registry(registry).get_runtime_setting(SETTINGS_KEY)
    return _clean(saved["value"] if saved else None)


def update_alert_settings(payload: Any, registry=None) -> dict:
    """Save the given settings and keep the others. Raises ValueError with a text for the user."""
    if not isinstance(payload, dict) or not set(payload) <= {"enabled", *LIMITS}:
        raise ValueError("Alert settings hold unknown fields.")
    if "enabled" in payload and type(payload["enabled"]) is not bool:
        raise ValueError("enabled must be true or false.")
    for name, (_default, lowest, highest) in LIMITS.items():
        if name in payload and (type(payload[name]) is not int or not lowest <= payload[name] <= highest):
            raise ValueError(f"{name} must be a whole number between {lowest} and {highest}.")

    def change(current):
        before = _clean(current)
        after = {**before, **payload}
        if after["enabled"] and not before["enabled"]:
            after["enabled_at"] = time.time()   # requests from before this moment never alert
        return after

    return _clean(_registry(registry).update_runtime_setting(SETTINGS_KEY, change))


# --- reading ------------------------------------------------------------------------------------------------------------

def new_requests(client, since: float, checked) -> list[dict]:
    """Finished requests that are not in ``checked``, slowest first. Reads server spans only."""
    rows = client.unscoped_rows(
        "SELECT ProjectId AS project_id, RevisionId AS revision_id, TraceId AS trace_id, "
        "toUnixTimestamp(min(Timestamp)) AS started, max(toFloat64(Duration)) / 1000000 AS duration_ms, "
        "any(HttpRoute) AS route, any(SpanAttributes['http.request.method']) AS method, "
        "max(toInt64OrNull(SpanAttributes['indexer.php.peak_memory_bytes'])) AS memory_bytes "
        f"FROM `{client.database}`.`{client.table}` "
        "WHERE SpanKind = 'Server' AND HttpRoute != '' AND ProjectId != '' AND RevisionId != '' AND Eligible "
        f"AND Timestamp >= now64() - INTERVAL {LOOKBACK_MINUTES} MINUTE AND Timestamp >= fromUnixTimestamp({int(since)}) "
        f"AND Timestamp + toIntervalNanosecond(Duration) <= now64() - INTERVAL {SETTLE_SECONDS} SECOND "
        # Load tests and replays are slow on purpose or by volume.
        "AND SpanAttributes['indexer.benchmark_run_id'] = '' "
        f"GROUP BY project_id, revision_id, trace_id ORDER BY duration_ms DESC LIMIT {MAX_CHECKED + MAX_REQUESTS_PER_SCAN} "
        + QUERY_LIMITS)
    fresh = [row for row in rows if _TRACE_ID.fullmatch(str(row.get("trace_id"))) and row["trace_id"] not in checked]
    return fresh[:MAX_REQUESTS_PER_SCAN]


def database_groups(client, requests: list[dict], settings: dict) -> dict[str, dict]:
    """By trace: the total database time and the query groups over a limit. ClickHouse does the grouping.

    A group is the operation, the tables and the issuing method, as in ``telemetry.runtime._database_summary``.
    """
    if not requests:
        return {}
    traces = ", ".join(f"'{row['trace_id']}'" for row in requests)
    started = min(int(row["started"]) for row in requests)
    rows = client.unscoped_rows(
        "SELECT trace_id, sum(total_ms) AS database_ms, "
        f"groupArrayIf({MAX_GROUPS_PER_REQUEST})((operation, tables, symbol_id, calls, total_ms, slowest_ms), "
        f"calls >= {int(settings['repeated_queries'])} OR slowest_ms > {int(settings['query_ms'])}) AS query_groups FROM ("
        "SELECT TraceId AS trace_id, SpanAttributes['db.operation.name'] AS operation, "
        "SpanAttributes['indexer.table_ids'] AS tables, SymbolId AS symbol_id, count() AS calls, "
        "sum(toFloat64(Duration)) / 1000000 AS total_ms, max(toFloat64(Duration)) / 1000000 AS slowest_ms "
        f"FROM `{client.database}`.`{client.table}` "
        f"WHERE SpanKind != 'Server' AND Eligible AND Timestamp >= fromUnixTimestamp({started}) AND TraceId IN ({traces}) "
        "AND (operation != '' OR tables != '') GROUP BY trace_id, operation, tables, symbol_id"
        ") GROUP BY trace_id " + QUERY_LIMITS)
    return {row["trace_id"]: row for row in rows}


# --- judging ------------------------------------------------------------------------------------------------------------

def _time(ms: float) -> str:
    return f"{ms / 1000:.1f} s" if ms >= 1000 else f"{ms:.0f} ms"


def _tables(value: Any) -> list[str]:
    try:
        decoded = json.loads(value) if isinstance(value, str) and value else value
    except ValueError:
        return []
    return [item for item in decoded if isinstance(item, str)][:32] if isinstance(decoded, list) else []


def evaluate(request: dict, database: dict | None, settings: dict) -> list[dict]:
    """The problems of one request, worst first: how far a value is over its limit decides."""
    from telemetry.runtime import _is_framework_query

    problems = []

    def add(kind: str, value: float, limit: float, text: str, *detail: str) -> None:
        problems.append({"kind": kind, "over": value / limit, "text": text,
                         "key": json.dumps([request["project_id"], request["method"], request["route"], kind, *detail])})

    duration = float(request.get("duration_ms") or 0)
    if duration > settings["request_ms"]:
        add("slow_request", duration, settings["request_ms"], f"took {_time(duration)}")
    # What PHP allocated above the request's start, not the memory of the whole worker.
    memory = float(request.get("memory_bytes") or 0) / (1024 * 1024)
    if memory > settings["memory_mb"]:
        add("high_memory", memory, settings["memory_mb"], f"used {memory:.0f} MB of memory")
    for operation, raw_tables, symbol, calls, total, slowest in (database or {}).get("query_groups") or []:
        tables, calls = _tables(raw_tables), int(calls)
        if _is_framework_query(tables, symbol):
            continue
        names = ", ".join(table.rsplit(".", 1)[-1].rsplit(":", 1)[-1] for table in tables[:3])
        query = f"{operation or 'Query'}{f' on {names}' if names else ''}"[:120]
        detail = (operation, raw_tables, symbol)
        if float(slowest) > settings["query_ms"]:
            add("slow_query", float(slowest), settings["query_ms"], f"{query} took {_time(float(slowest))}", *detail)
        # Without tables a group mixes unrelated statements (cache reads, BEGIN and COMMIT), so its count says nothing.
        if tables and calls >= settings["repeated_queries"]:
            add("repeated_query", calls, settings["repeated_queries"],
                f"{query} ran {calls} times ({_time(float(total))})", *detail)
    return sorted(problems, key=lambda item: -item["over"])


def _alert(request: dict, database: dict | None, problems: list[dict]) -> dict:
    worst = problems[0]
    endpoint = f"{request['method']} {request['route']}".strip()[:160]
    lines = [item["text"][0].upper() + item["text"][1:] for item in problems[1:4]]
    duration = float(request.get("duration_ms") or 0)
    if worst["kind"] != "slow_request" and not any(item["kind"] == "slow_request" for item in problems):
        lines.append(f"Request took {_time(duration)}")
    if database and duration > 0:
        lines.append(f"Database {min(1.0, float(database['database_ms']) / duration):.0%} of the time")
    lines.append(f"Project {request['project_id']}")
    separator = " " if worst["kind"] == "slow_request" else ": "
    return {"project_id": request["project_id"], "revision_id": request["revision_id"], "trace_id": request["trace_id"],
            "kind": worst["kind"], "title": endpoint + separator + worst["text"], "body": " · ".join(lines),
            "panel": "database" if worst["kind"] in ("slow_query", "repeated_query") else "overview"}


# --- scanning -----------------------------------------------------------------------------------------------------------

class AlertWorker:
    """One scan at a time. ``step`` returns the seconds until the next one."""

    def __init__(self, ready: Callable[[], bool], store=None, registry=None, client: Callable[[], Any] | None = None):
        self._ready, self._store, self._given_registry, self._client = ready, store, registry, client
        self._checked: OrderedDict[str, None] = OrderedDict()
        self._failures = 0
        self.paused: dict | None = None

    def step(self) -> float:
        try:
            settings = alert_settings(self._given_registry)
            if not settings["enabled"]:
                self._failures, self.paused = 0, None
                self._checked.clear()
                return SCAN_SECONDS
            if self._ready():
                self.scan(settings)
                self._failures, self.paused = 0, None
            return SCAN_SECONDS
        except Exception as exc:  # noqa: BLE001 — the thread outlives every failed scan
            wait = min(LONGEST_PAUSE_SECONDS, FIRST_PAUSE_SECONDS * 2 ** min(self._failures, 10))
            self._failures += 1
            reason = _reason(exc)
            self.paused = {"reason": reason, "until": datetime.fromtimestamp(time.time() + wait, timezone.utc).isoformat()}
            logger.warning("Runtime alert scan failed, next try in %d s: %s (%s)", wait, reason, type(exc).__name__)
            return wait

    def scan(self, settings: dict) -> int:
        """Check new requests, store their alerts and tell open browsers. Returns the number of alerts."""
        client = self._client() if self._client else _clickhouse()
        if not client.configured:
            return 0
        requests = new_requests(client, settings["enabled_at"] or time.time(), self._checked)
        if not requests:
            return 0
        databases = database_groups(client, requests, settings)
        for request in requests:
            self._checked[request["trace_id"]] = None
        while len(self._checked) > MAX_CHECKED:
            self._checked.popitem(last=False)

        found = []
        for request in requests:
            database = databases.get(request["trace_id"])
            problems = evaluate(request, database, settings)
            if problems and self._indexed(request):
                found.append((request, database, problems))
        if not found:
            return 0
        # Worst requests first, so one route's problem is reported with its worst example.
        found.sort(key=lambda item: -item[2][0]["over"])
        store = self._store or _default_store()
        alerts = []
        for request, database, problems in found:
            allowed = store.take_unless_quiet(request["project_id"], [item["key"] for item in problems], settings["quiet_minutes"] * 60)
            problems = [item for item in problems if item["key"] in allowed]
            if problems:
                alerts.append(_alert(request, database, problems))
        if not alerts:
            return 0
        shown, rest = alerts[:MAX_ALERTS_PER_SCAN], alerts[MAX_ALERTS_PER_SCAN:]
        store.add(shown + _summaries(rest))
        from telemetry.events import publish_runtime_alert
        publish_runtime_alert()
        return len(shown) + len(_summaries(rest))

    def _indexed(self, request: dict) -> bool:
        """Runtime can only open requests of a revision it knows."""
        registry = _registry(self._given_registry)
        try:
            return registry.get_by_revision_id(request["project_id"], request["revision_id"]) is not None
        except (KeyError, ValueError):
            return False


def _summaries(alerts: list[dict]) -> list[dict]:
    """One alert per project for everything beyond the first few of a scan."""
    projects: dict[str, list[dict]] = {}
    for alert in alerts:
        projects.setdefault(alert["project_id"], []).append(alert)
    return [{"project_id": project, "revision_id": items[0]["revision_id"], "trace_id": None, "kind": "summary",
             "title": "1 more request with a problem" if len(items) == 1 else f"{len(items)} more requests with problems",
             "body": f"Project {project} · {items[0]['title']}", "panel": None} for project, items in projects.items()]


def _reason(exc: Exception) -> str:
    if isinstance(exc, HTTPError):
        code = (exc.headers.get("X-ClickHouse-Exception-Code") if exc.headers else None) or ""
        if code == "241":
            return "ClickHouse stopped the check because it is short of memory."
        if code in ("159", "160"):
            return "ClickHouse stopped the check because it took too long."
    return "The recorded requests could not be read."


def _clickhouse():
    from telemetry.runtime import ClickHouseRuntime
    return ClickHouseRuntime()


def _default_store():
    from telemetry.alert_store import AlertStore
    return AlertStore()


_worker: AlertWorker | None = None


def alert_status() -> dict:
    """The settings with their allowed ranges, and why alerts are paused, if they are."""
    return {**alert_settings(), "ranges": {name: {"min": low, "max": high} for name, (_d, low, high) in LIMITS.items()},
            "paused": _worker.paused if _worker else None}


def start_alert_worker(ready: Callable[[], bool]) -> None:
    global _worker
    if _worker is not None:
        return
    worker = _worker = AlertWorker(ready)

    def run() -> None:
        while True:
            time.sleep(worker.step())

    threading.Thread(target=run, name="runtime-alerts", daemon=True).start()
