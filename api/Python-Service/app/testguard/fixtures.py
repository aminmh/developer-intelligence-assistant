"""Recorded fixtures for a front end's tests: an MSW handler file and JSON fixtures built from the back end's
newest baseline recordings (@.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 44-46).

Only the ``Content-Type`` header of a recording is kept (clause 45): cookies, tokens and every other header stay
behind. An operation the front end calls that has no recording is listed as missing; nothing is invented
(clause 46). Read access to both projects is checked by the web server before the result leaves it; this module
names the provider project it read so that check can be made.
"""
from __future__ import annotations

import json
from typing import Any

from projects.api_paths import partners, path_matches, route_fit
from testguard.crossapp import recorded_responses

MAX_OPERATIONS = 100
MAX_FIXTURE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 4 * 1024 * 1024
HANDLER_FILE = "mocks/handlers.ts"


class FixturesUnavailable(Exception):
    """No provider, or nothing recorded: the message says what to do."""


def _slug(method: str, address: str) -> str:
    out, last = [], ""
    for char in f"{method}-{address}".lower():
        keep = char if char.isalnum() else "-"
        if keep == "-" and last == "-":
            continue
        out.append(keep)
        last = keep
    return "".join(out).strip("-")[:80] or "response"


def msw_path(address: str) -> str:
    """``/api/orders/{id}`` → ``*/api/orders/:id`` (any host, MSW path parameters)."""
    parts = []
    for segment in address.split("?", 1)[0].split("/"):
        if segment.startswith("{") and segment.endswith("}"):
            name = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in segment[1:-1]) or "param"
            parts.append(":" + name)
        else:
            parts.append(segment)
    path = "/".join(parts)
    return "*" + (path if path.startswith("/") else "/" + path)


def _operations(ui_map: dict[str, Any]) -> list[tuple[str, str]]:
    seen: dict[tuple[str, str], None] = {}
    for call in ui_map.get("http_calls") or []:
        url = str(call.get("url") or "")
        if url.startswith("/") or "://" in url:
            address = "/" + url.split("://", 1)[1].split("/", 1)[1] if "://" in url and "/" in url.split("://", 1)[1] else url
            seen.setdefault((str(call.get("method") or "GET").upper(), address.split("?", 1)[0]), None)
    return list(seen)[:MAX_OPERATIONS]


def _pick(method: str, address: str, recorded: list[dict[str, Any]]) -> dict[str, Any] | None:
    matches = [r for r in recorded if (method in ("*", "") or r["method"] in (method, "ANY")) and path_matches(address, r["path"])]
    if not matches:
        return None
    # The most specific route; a success over an error; a recording with its body over one kept as a digest.
    return max(matches, key=lambda r: (route_fit(address, r["path"]), 200 <= int(r["status"] or 0) < 300, r["body"] is not None))


def build(ui_map: dict[str, Any], recorded: list[dict[str, Any]]) -> dict[str, Any]:
    """``{"files": [{"path", "content"}], "operations": [...], "missing": [...]}`` for one consumer revision."""
    fixtures: list[dict[str, str]] = []
    handlers: list[str] = []
    imports: list[str] = []
    operations: list[dict[str, Any]] = []
    missing: list[dict[str, str]] = []
    total = 0
    for method, address in _operations(ui_map):
        row = _pick(method, address, recorded)
        if row is None:
            missing.append({"method": method, "address": address,
                            "reason": "The back end's newest baseline has no recording of this route."})
            continue
        if row["body"] is None and int(row["status"] or 0) != 204:
            missing.append({"method": method, "address": address,
                            "reason": "The recording kept only a digest of the body (too large)."})
            continue
        content_type = str(row.get("content_type") or "").split(";", 1)[0].strip()
        status = int(row["status"])
        verb = method.lower() if method.lower() in ("get", "post", "put", "patch", "delete", "head", "options") else "all"
        name = _slug(method, address)
        body = row["body"] or b""
        if len(body) > MAX_FIXTURE_BYTES or total + len(body) > MAX_TOTAL_BYTES:
            missing.append({"method": method, "address": address,
                            "reason": f"The recorded body is over the {MAX_FIXTURE_BYTES // 1024} KB fixture limit."})
            continue
        total += len(body)
        parsed: Any = None
        if "json" in content_type and body:
            try:
                parsed = json.loads(body)
            except ValueError:
                parsed = None
        if parsed is not None:
            variable = "".join(part.capitalize() if i else part for i, part in enumerate(name.split("-")))
            fixtures.append({"path": f"mocks/fixtures/{name}.json", "content": json.dumps(parsed, indent=2) + "\n"})
            imports.append(f"import {variable} from './fixtures/{name}.json';")
            handlers.append(f"  http.{verb}('{msw_path(address)}', () => HttpResponse.json({variable}, "
                            f"{{ status: {status} }})),")
        else:
            text = body.decode("utf-8", errors="replace")
            headers = f", headers: {{ 'Content-Type': {json.dumps(content_type)} }}" if content_type else ""
            handlers.append(f"  http.{verb}('{msw_path(address)}', () => new HttpResponse({json.dumps(text) if text else 'null'}, "
                            f"{{ status: {status}{headers} }})),")
        operations.append({"method": method, "address": address, "route": f"{row['method']} {row['path']}",
                           "status": status, "content_type": content_type, "recorded_at": row.get("recorded_at"),
                           "baseline_id": row.get("baseline_id")})
    header = ["// Generated by Developer Assistant from the back end's recorded baseline responses.",
              "// Only Content-Type is kept from the recorded headers. Regenerate after the back end changes.",
              "import { http, HttpResponse } from 'msw';", *imports, "",
              "export const handlers = [", *handlers, "];", ""]
    files = [{"path": HANDLER_FILE, "content": "\n".join(header)}, *fixtures] if operations else []
    return {"files": files, "operations": operations, "missing": missing}


def api_fixtures(project_id: str, revision_id: str, *, provider_project_id: str | None = None, contracts: Any = None,
                 ui_map_loader: Any = None, regression_store: Any = None, recordings: Any = None) -> dict[str, Any]:
    """Fixtures for the consumer ``project_id`` at ``revision_id`` from its provider's recordings."""
    from modules.registry import why_off

    if off := why_off("frontend"):
        raise FixturesUnavailable(f"Fixtures cannot be written. {off}")
    if contracts is None:
        from api_contracts.store import default_store
        contracts = default_store()
    providers = [p for p in partners(project_id, contracts) if p.role == "provider"]
    if provider_project_id is not None:
        providers = [p for p in providers if p.project_id == provider_project_id]
    if not providers:
        raise FixturesUnavailable("No back end is linked to this project: attach the API contract it consumes, or "
                                  "link the back end project, then record a baseline there.")
    if len(providers) > 1:
        raise FixturesUnavailable("More than one back end is linked to this project; name one with "
                                  "provider_project_id: " + ", ".join(sorted(p.project_id for p in providers)) + ".")
    provider = providers[0].project_id
    if ui_map_loader is None:
        from projects.frontend.service import ui_map_for_revision as ui_map_loader
    if regression_store is None:
        from regression.store import RegressionStore
        regression_store = RegressionStore()
    if recordings is None:
        from regression.recordings import Recordings
        recordings = Recordings()
    ui_map = ui_map_loader(project_id, revision_id) or {}
    recorded = recorded_responses(provider, store=regression_store, recordings=recordings)
    head = {"project_id": project_id, "revision_id": revision_id, "provider_project_id": provider,
            "baseline_id": recorded[0]["baseline_id"] if recorded else None}
    if not recorded:
        raise FixturesUnavailable(f"Back end {provider} has no recorded baseline yet. Record one under Code Quality > "
                                  "Regression > Baselines, then ask again.")
    return {**head, **build(ui_map, recorded),
            "use": "Save the files under src/, then in your test setup: setupServer(...handlers) from 'msw/node'."}


__all__ = ["FixturesUnavailable", "HANDLER_FILE", "api_fixtures", "build", "msw_path"]
