"""Sentry traces → rows of the Runtime span table, with no payloads
(.archcore/runtime-telemetry/sentry-runtime-evidence.spec.md clauses 22–26, 29;
.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md).

The rows carry the same ``indexer.*`` attributes the PHP SDK sets, so the existing rollups, graph
facts and Runtime views read them unchanged. Span descriptions are read only to parse a database
operation and table names, or a server method and route; they are never stored. Sentry's trace
format is read defensively: unknown or malformed items are skipped, never guessed.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Iterator

from telemetry.sentry.resolve import SymbolIndex

SCHEMA_VERSION = "indexer-telemetry-v2"
SPAN_NAME = "runtime.span"  # the collector's privacy transform names every span this way
_HEX_ID = re.compile(r"[0-9a-f]{16}|[0-9a-f]{32}")
_OK_STATUSES = {"", "ok", "unset", "unknown"}
_SQL_OPERATION = re.compile(r"^\s*(?:/\*.*?\*/\s*)?(select|insert|update|delete|replace|upsert|merge|with)\b", re.I | re.S)
_SQL_TABLE = re.compile(
    r"\b(?:from|join|into|update|table)\s+((?:[`\"\[]?[A-Za-z_][\w$]*[`\"\]]?\.)?[`\"\[]?[A-Za-z_][\w$]*[`\"\]]?)", re.I)
_SQL_KEYWORDS = {"select", "lateral", "unnest", "values", "set", "where", "only", "dual"}
_METHOD_ROUTE = re.compile(r"^(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s+(/\S*)$", re.I)


# --- database statements (clause 23) ---------------------------------------------------------------

def sql_summary(statement: Any) -> tuple[str, list[str]]:
    """``(OPERATION, table names)`` of a statement; the statement itself is dropped by the caller."""
    text = str(statement or "")
    match = _SQL_OPERATION.match(text)
    operation = (match.group(1).upper() if match else "")
    if operation == "WITH":
        operation = "SELECT"
    tables: list[str] = []
    for raw in _SQL_TABLE.findall(text):
        name = re.sub(r"[`\"\[\]]", "", raw)
        if name.lower() in _SQL_KEYWORDS or name in tables:
            continue
        tables.append(name[:190])
    return operation, tables[:20]


# --- route → handler (clause 24) -------------------------------------------------------------------

def _path_key(path: Any) -> str:
    text = "/" + str(path or "").strip().strip("/")
    return re.sub(r"\{[^}/]+\}", "{}", text.lower())


def _snake(text: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", text).lower()


def _default_route_name(route: dict[str, Any]) -> tuple[str, str] | None:
    """(route name, handler symbol) for an attribute route of ``src/Controller/**/XController.php``.

    Symfony names a route without an explicit name after its class and method: ``App\\Controller\\Tenant\\SessionClientController``
    ``::index`` becomes ``app_tenant_session_client_index``. The class is the PSR-4 guess ``src/`` → ``App\\``.
    """
    file = str(route.get("file") or "")
    action = re.split(r"::|@", str(route.get("action") or ""))
    if not (file.startswith("src/") and file.endswith("Controller.php") and len(action) == 2 and action[1]):
        return None
    parts = file[len("src/"):-len(".php")].split("/")
    class_name = "App\\" + "\\".join(parts)
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\\[A-Za-z_][A-Za-z0-9_]*)*", class_name) or not re.fullmatch(r"\w+", action[1]):
        return None
    words = ["app", *(_snake(part) for part in parts[:-1] if part != "Controller"), _snake(parts[-1][:-len("Controller")]), _snake(action[1])]
    return "_".join(words), f"{class_name}::{action[1]}"


class HandlerIndex:
    """Static routes of one revision: (method, route) or a controller action → handler symbol."""

    def __init__(self, routes: list[dict[str, Any]]):
        from telemetry.symbols import normalize

        self._by_route: dict[tuple[str, str], str] = {}
        self._by_name: dict[str, str] = {}
        for route in routes:
            default = _default_route_name(route)
            if default:
                self._by_name.setdefault(default[0], default[1])
            try:
                symbol = normalize({"kind": "controller", "controller": route.get("action")})
            except (ValueError, TypeError, AttributeError):
                continue
            self._by_route.setdefault((str(route.get("method") or "ANY").upper(), _path_key(route.get("path"))), symbol)

    def named(self, route_name: str) -> str | None:
        """The handler of a route by the name Symfony gives it when the route sets none (``app_tenant_orders_index``)."""
        return self._by_name.get(route_name.strip())

    def handler(self, method: str, route: str, transaction: str = "") -> str | None:
        """The handler symbol id; a transaction named after its controller action names it directly."""
        from telemetry.symbols import normalize

        if transaction and ("@" in transaction or "::" in transaction) and "\\" in transaction:
            try:
                return normalize({"kind": "controller", "controller": transaction.strip()})
            except ValueError:
                pass
        key = _path_key(route)
        return self._by_route.get((method.upper(), key)) or self._by_route.get(("ANY", key))


# --- trace walking ---------------------------------------------------------------------------------

def _attributes(item: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for key in ("additional_attributes", "attributes", "data"):
        value = item.get(key)
        if isinstance(value, dict):
            merged.update(value)
    return merged


def _span_id(value: Any) -> str | None:
    text = str(value or "").lower()
    return text if _HEX_ID.fullmatch(text) else None


def _timestamp(value: Any) -> datetime | None:
    if isinstance(value, (int, float)) and value > 0:
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def _kind(op: str, is_root: bool) -> str:
    if op == "http.server" or (is_root and not op):
        return "Server"
    if op.startswith(("db", "http.client", "cache", "queue.publish")):
        return "Client"
    return "Internal"


def _frame(attrs: dict[str, Any]) -> dict[str, Any] | None:
    function, namespace = attrs.get("code.function"), attrs.get("code.namespace")
    path, line = attrs.get("code.filepath"), attrs.get("code.lineno")
    if not function and not path:
        return None
    try:
        line = int(line) if line is not None else None
    except (TypeError, ValueError):
        line = None
    return {"function": function, "module": namespace, "path": path or "", "line": line}


def walk(items: list[dict[str, Any]], parent: str = "", ancestor_symbol: str | None = None,
         depth: int = 0) -> Iterator[tuple[dict[str, Any], str, str | None, bool]]:
    """``(item, parent span id, nearest ancestor symbol, is root)`` depth-first; symbols are filled by the caller."""
    for item in items:
        if not isinstance(item, dict) or depth > 64:
            continue
        yield item, parent, ancestor_symbol, depth == 0
        children = item.get("children")
        if isinstance(children, list):
            yield from walk(children, _span_id(item.get("event_id") or item.get("span_id")) or parent,
                            item.get("_symbol") or ancestor_symbol, depth + 1)


def trace_rows(tree: list[dict[str, Any]], *, trace_id: str, project_id: str, revision: dict[str, Any],
               symbols: SymbolIndex | None, handlers: HandlerIndex | None,
               sample_rate: float | None = None, service: str = "sentry") -> list[dict[str, Any]]:
    """Span-table rows for one trace (clauses 22–26, 29). Items without a valid id or time are skipped."""
    resource = {"indexer.project_id": project_id, "indexer.revision_id": str(revision.get("revision_id") or ""),
                "indexer.code_dirty": "false", "indexer.schema.version": SCHEMA_VERSION, "indexer.source": "sentry",
                "service.name": service}
    if sample_rate is not None and 0 < sample_rate <= 1:
        resource["indexer.sampling.ratio"] = f"{sample_rate:g}"
    rows: list[dict[str, Any]] = []
    for item, parent, ancestor, is_root in walk(tree):
        span_id = _span_id(item.get("event_id") or item.get("span_id"))
        started = _timestamp(item.get("start_timestamp") or item.get("timestamp"))
        if span_id is None or started is None:
            continue
        op = str(item.get("op") or "").lower()
        attrs = _attributes(item)
        kind = _kind(op, is_root)
        span_attrs: dict[str, str] = {"sentry.op": op[:64]} if op else {}
        symbol: str | None = None

        if kind == "Server":
            transaction = str(item.get("transaction") or "")
            method = str(attrs.get("http.request.method") or "").upper()
            route = str(attrs.get("http.route") or "")
            named = _METHOD_ROUTE.match(transaction)
            if named:
                method, route = method or named.group(1).upper(), route or named.group(2)
            elif not route and transaction.startswith("/"):
                route = transaction
            route = route.split("?", 1)[0][:300]
            if method:
                span_attrs["http.request.method"] = method[:16]
            if route:
                span_attrs["http.route"] = route
            status_code = attrs.get("http.response.status_code")
            if isinstance(status_code, (int, str)) and str(status_code).isdigit():
                span_attrs["http.response.status_code"] = str(status_code)
            symbol = handlers.handler(method, route, transaction) if handlers else None
            if symbol and method and route:
                span_attrs["indexer.route_id"] = f"route:{method} {route}"
        else:
            frame = _frame(attrs)
            if frame and symbols is not None:
                resolved = symbols.resolve(frame)
                symbol = resolved.get("symbol_id")
            for key in ("code.function", "code.namespace", "code.filepath", "code.lineno"):
                if attrs.get(key) not in (None, ""):
                    span_attrs[key] = str(attrs[key])[:300]
            if op.startswith("db"):
                operation, tables = sql_summary(item.get("description"))
                if operation:
                    span_attrs["db.operation.name"] = operation
                if tables:
                    span_attrs["indexer.table_ids"] = json.dumps(tables)
                if attrs.get("db.system"):
                    span_attrs["db.system.name"] = str(attrs["db.system"])[:32]
                symbol = symbol or ancestor  # clause 29
                if symbol:
                    # The PHP SDK names the calling method on database spans both ways; match it.
                    span_attrs["indexer.caller.symbol_id"] = symbol
        if symbol:
            span_attrs["indexer.symbol_id"] = symbol
        item["_symbol"] = symbol if kind != "Client" else None  # children inherit only method symbols

        status = str(item.get("status") or attrs.get("span.status") or "").lower()
        failed = status not in _OK_STATUSES or bool(item.get("errors"))
        duration_ms = item.get("duration")
        if not isinstance(duration_ms, (int, float)) or duration_ms < 0:
            ended = _timestamp(item.get("end_timestamp"))
            duration_ms = max(0.0, (ended - started).total_seconds() * 1000) if ended else 0.0
        rows.append({
            "Timestamp": started.strftime("%Y-%m-%d %H:%M:%S.%f"),
            "TraceId": trace_id, "SpanId": span_id, "ParentSpanId": parent if parent != span_id else "",
            "TraceState": "", "SpanName": SPAN_NAME, "SpanKind": kind, "ServiceName": service,
            "ResourceAttributes": resource, "ScopeName": "sentry-import", "ScopeVersion": "1",
            "SpanAttributes": span_attrs, "Duration": int(float(duration_ms) * 1_000_000),
            "StatusCode": "Error" if failed else ("Ok" if status == "ok" else "Unset"), "StatusMessage": "",
        })
    return rows


# --- writing (clauses 26–27, F4) -------------------------------------------------------------------

_COLUMNS = ("Timestamp", "TraceId", "SpanId", "ParentSpanId", "TraceState", "SpanName", "SpanKind", "ServiceName",
            "ResourceAttributes", "ScopeName", "ScopeVersion", "SpanAttributes", "Duration", "StatusCode",
            "StatusMessage")


class SpanWriter:
    """Writes Sentry span rows into the Runtime span table the collector also fills."""

    def __init__(self, client: Any = None):
        if client is None:
            from telemetry.runtime import ClickHouseRuntime
            from telemetry.span_schema import ensure_active_span_schema

            client = ClickHouseRuntime()
            if not client.configured:
                raise RuntimeError("The Runtime span table is not configured")
            ensure_active_span_schema()
        self.client = client
        self._table = f"`{client.database}`.`{client.table}`"

    def imported_traces(self, project_id: str, revision_id: str, trace_ids: list[str]) -> set[str]:
        """Traces already imported from Sentry for this revision, so a retried sync adds no duplicates."""
        if not trace_ids:
            return set()
        rows = self.client.rows(
            f"SELECT DISTINCT TraceId AS trace_id FROM {self._table} WHERE ProjectId = {{project_id:String}} "
            "AND RevisionId = {revision_id:String} AND ResourceAttributes['indexer.source'] = 'sentry' "
            "AND has({trace_ids:Array(String)}, TraceId)",
            project_id, revision_id, {"param_trace_ids": "[" + ",".join(f"'{t}'" for t in trace_ids if _HEX_ID.fullmatch(t)) + "]"})
        return {str(row.get("trace_id")) for row in rows}

    def collector_hours(self, project_id: str, revision_id: str, first: str, last: str) -> set[str]:
        """Hours (``YYYY-MM-DD HH:00:00``) in which the collector reported spans for this revision (clause 27)."""
        rows = self.client.rows(
            f"SELECT DISTINCT toString(toStartOfHour(Timestamp)) AS hour FROM {self._table} "
            "WHERE ProjectId = {project_id:String} AND RevisionId = {revision_id:String} "
            "AND ResourceAttributes['indexer.source'] != 'sentry' "
            "AND Timestamp >= toStartOfHour(parseDateTime64BestEffort({first:String}, 9)) "
            "AND Timestamp < toStartOfHour(parseDateTime64BestEffort({last:String}, 9)) + INTERVAL 1 HOUR",
            project_id, revision_id, {"param_first": first, "param_last": last})
        return {str(row.get("hour")) for row in rows}

    def write(self, rows: list[dict[str, Any]]) -> int:
        if not rows:
            return 0
        body = "\n".join(json.dumps({key: row[key] for key in _COLUMNS}, separators=(",", ":")) for row in rows)
        self.client.execute(f"INSERT INTO {self._table} ({', '.join(_COLUMNS)}) FORMAT JSONEachRow",
                            body=body.encode("utf-8"), timeout=60)
        return len(rows)


def hour_of(row: dict[str, Any]) -> str:
    return row["Timestamp"][:13] + ":00:00"


def span_sources(client: Any, project_id: str, revision_id: str) -> dict[str, int] | None:
    """Clause 32: how many of a revision's eligible spans came from the collector and from Sentry.

    Read from the raw span table, so it covers the sampled-span retention window, not older rollups.
    None when the table cannot be read.
    """
    from telemetry.span_schema import SPAN_SCOPE

    try:
        rows = client.rows(
            f"SELECT ResourceAttributes['indexer.source'] = 'sentry' AS sentry, count() AS spans "
            f"FROM `{client.database}`.`{client.table}` WHERE {SPAN_SCOPE} GROUP BY sentry",
            project_id, revision_id)
    except Exception:  # noqa: BLE001 — the label is informational
        return None
    counts = {"collector": 0, "sentry": 0}
    for row in rows:
        counts["sentry" if int(row.get("sentry") or 0) else "collector"] += int(row.get("spans") or 0)
    return counts
