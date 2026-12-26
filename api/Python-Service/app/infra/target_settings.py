"""What a saved live target holds, checked before it is stored: address, sign-in, live checks and benchmark settings.

Benchmarks, live checks and replay read the same target (see ``infra.live_targets``), so saving one needs no module.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from typing import Any
from uuid import uuid4

from infra.live_targets import (
    LiveTargetStore, PerformanceError, is_local_origin, validate_host_override, validate_origin, validate_route,
)

MAX_VUS = 50
MAX_DURATION_SECONDS = 300
MIN_DURATION_SECONDS = 5
MAX_STAGES = 10
MAX_RATE_PER_SECOND = 500
MAX_THINK_TIME_MS = 2000
MAX_WARMUP_SECONDS = 60
EXECUTORS = ("constant_vus", "ramping_vus", "constant_arrival_rate")
CSRF_MODES = ("none", "header", "field")
_FIELD_NAME = re.compile(r"^[A-Za-z0-9_.\[\]-]{1,128}$")
_HEADER_NAME = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_JSON_FIELD = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_BROWSER_HOST = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?(?::\d{1,5})?$")
MAX_BROWSER_HOSTS = 20
MAX_BROWSER_PAGES = 10


def _whole(value: Any, name: str, low: int, high: int, default: int) -> int:
    try:
        number = int(default if value is None or value == "" else value)
    except (TypeError, ValueError) as exc:
        raise PerformanceError(f"{name} must be a whole number.") from exc
    if not low <= number <= high:
        raise PerformanceError(f"{name} must be between {low} and {high}.")
    return number


def validate_workload(value: dict) -> dict:
    executor = value.get("executor") or "constant_vus"
    if executor not in EXECUTORS:
        raise PerformanceError("Choose constant virtual users, ramping virtual users or constant arrival rate.")
    workload = {"executor": executor,
                "virtual_users": _whole(value.get("virtual_users"), "Virtual users", 1, MAX_VUS, 1),
                "duration_seconds": _whole(value.get("duration_seconds"), "Duration (seconds)",
                                           MIN_DURATION_SECONDS, MAX_DURATION_SECONDS, 30),
                "think_time_ms": _whole(value.get("think_time_ms"), "Think time (ms)", 0, MAX_THINK_TIME_MS, 100),
                "warmup_seconds": _whole(value.get("warmup_seconds"), "Warm-up (seconds)", 0, MAX_WARMUP_SECONDS, 0)}
    if executor == "constant_arrival_rate":
        workload["rate_per_second"] = _whole(value.get("rate_per_second"), "Requests per second", 1, MAX_RATE_PER_SECOND, 10)
        workload["max_virtual_users"] = _whole(value.get("max_virtual_users"), "Maximum virtual users", 1, MAX_VUS, 20)
    if executor == "ramping_vus":
        stages = value.get("stages")
        if not isinstance(stages, list) or not 1 <= len(stages) <= MAX_STAGES:
            raise PerformanceError(f"Ramping needs 1 to {MAX_STAGES} stages.")
        clean = []
        for stage in stages:
            if not isinstance(stage, dict):
                raise PerformanceError("Each ramping stage needs a duration and a target.")
            clean.append({"duration_seconds": _whole(stage.get("duration_seconds"), "Stage duration (seconds)", 1, MAX_DURATION_SECONDS, 10),
                          "target": _whole(stage.get("target"), "Stage target virtual users", 0, MAX_VUS, 1)})
        total = sum(stage["duration_seconds"] for stage in clean)
        if not MIN_DURATION_SECONDS <= total <= MAX_DURATION_SECONDS:
            raise PerformanceError(f"Ramping stages must add up to {MIN_DURATION_SECONDS}-{MAX_DURATION_SECONDS} seconds.")
        workload["stages"] = clean
        workload["duration_seconds"] = total
        workload["virtual_users"] = max(1, max(stage["target"] for stage in clean))
    return workload


def _fraction(value: Any, message: str, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise PerformanceError(message) from exc
    if not 0 <= number <= high:
        raise PerformanceError(message)
    return number


def validate_thresholds(value: Any) -> dict:
    """Route budgets (p95, error rate) and page budgets for browser audits (LCP, TBT, CLS)."""
    if not isinstance(value, dict):
        return {}
    result = {}
    if value.get("p95_ms") not in (None, ""):
        result["p95_ms"] = _whole(value.get("p95_ms"), "p95 budget (ms)", 1, 600_000, 1)
    if value.get("error_rate") not in (None, ""):
        result["error_rate"] = _fraction(value["error_rate"], "Error-rate budget must be a number between 0 and 1.", 1)
    if value.get("lcp_ms") not in (None, ""):
        result["lcp_ms"] = _whole(value.get("lcp_ms"), "Largest Contentful Paint budget (ms)", 1, 600_000, 1)
    if value.get("tbt_ms") not in (None, ""):
        result["tbt_ms"] = _whole(value.get("tbt_ms"), "Total Blocking Time budget (ms)", 0, 600_000, 0)
    if value.get("cls") not in (None, ""):
        result["cls"] = _fraction(value["cls"], "Cumulative Layout Shift budget must be a number between 0 and 10.", 10)
    return result


def _validate_browser_hosts(value: Any) -> list[str]:
    """Third-party hosts a page may reach during browser audits (live spec clause 31g)."""
    if value in (None, ""):
        return []
    if not isinstance(value, list) or len(value) > MAX_BROWSER_HOSTS:
        raise PerformanceError(f"List at most {MAX_BROWSER_HOSTS} extra hosts for browser audits.")
    hosts = []
    for item in value:
        host = str(item or "").strip().lower()
        if not _BROWSER_HOST.fullmatch(host) or ".." in host:
            raise PerformanceError("Extra hosts are host names such as cdn.example.com, optionally with a port.")
        hosts.append(host)
    return list(dict.fromkeys(hosts))


def _validate_browser_pages(value: Any) -> list[str]:
    """Pages the user lists for browser audits; they come before indexed front-end routes (clause 31b)."""
    if value in (None, ""):
        return []
    if not isinstance(value, list) or len(value) > MAX_BROWSER_PAGES:
        raise PerformanceError(f"List at most {MAX_BROWSER_PAGES} pages for browser audits.")
    return list(dict.fromkeys(validate_route(str(item or "").strip()) for item in value))


def _validate_revision_check(value: Any) -> dict | None:
    """How the target reports the commit it runs (live spec clause 6a): a JSON path and field, or a header."""
    if value in (None, "") or (isinstance(value, dict) and value.get("kind") in (None, "", "none")):
        return None
    if not isinstance(value, dict) or value.get("kind") not in ("path", "header"):
        raise PerformanceError("The revision check is either a path answering JSON or a response header.")
    if value["kind"] == "header":
        header = str(value.get("header") or "").strip()
        if not _HEADER_NAME.fullmatch(header):
            raise PerformanceError("Enter the response header that carries the running commit, for example X-Revision.")
        return {"kind": "header", "header": header}
    field = str(value.get("field") or "").strip()
    if not _JSON_FIELD.fullmatch(field):
        raise PerformanceError("Enter the JSON field that holds the running commit, for example commit.")
    return {"kind": "path", "path": validate_route(str(value.get("path") or "").strip()), "field": field}


def validate_login(value: Any) -> dict:
    login = value if isinstance(value, dict) else {}
    for key in ("login_path", "username_field", "password_field"):
        item = login.get(key)
        if not isinstance(item, str) or not item or len(item) > 512:
            raise PerformanceError("HTTP login requires a login path and username/password field names.")
    for key in ("username_field", "password_field"):
        if not _FIELD_NAME.fullmatch(login[key]):
            raise PerformanceError("Login field names may only use letters, digits, '_', '-', '.', and brackets.")
    csrf_mode = login.get("csrf_mode")
    if csrf_mode is None:  # settings saved before CSRF modes existed
        csrf_mode = "field" if login.get("csrf_cookie_name") and login.get("csrf_field_name") else "none"
    if csrf_mode not in CSRF_MODES:
        raise PerformanceError("Choose a CSRF mode: none, header, or form field.")
    clean = {"login_path": validate_route(login["login_path"]), "username_field": login["username_field"],
             "password_field": login["password_field"], "csrf_mode": csrf_mode,
             "csrf_path": validate_route(login["csrf_path"]) if login.get("csrf_path") else None,
             "csrf_cookie_name": "", "csrf_field_name": "", "csrf_header_name": "",
             "check_path": validate_route(login["check_path"]) if login.get("check_path") else None}
    if login.get("body") == "json":   # otherwise form fields
        clean["body"] = "json"
    if csrf_mode != "none":
        cookie = str(login.get("csrf_cookie_name") or "")
        if not _FIELD_NAME.fullmatch(cookie):
            raise PerformanceError("Enter the CSRF cookie name, for example XSRF-TOKEN.")
        clean["csrf_cookie_name"] = cookie
    if csrf_mode == "field":
        field = str(login.get("csrf_field_name") or "")
        if not _FIELD_NAME.fullmatch(field):
            raise PerformanceError("Enter the CSRF form field name, for example _token.")
        clean["csrf_field_name"] = field
    if csrf_mode == "header":
        header = str(login.get("csrf_header_name") or "X-XSRF-TOKEN")
        if not _HEADER_NAME.fullmatch(header):
            raise PerformanceError("The CSRF header name may only use letters, digits, and '-'.")
        clean["csrf_header_name"] = header
    return clean


def validate_target(value: Any) -> dict:
    if not isinstance(value, dict):
        raise PerformanceError("Target settings are invalid.")
    origin = validate_origin(value.get("origin"))
    name = str(value.get("name") or "").strip()[:80] or origin
    auth_mode = value.get("auth_mode", "public")
    if auth_mode not in {"public", "bearer", "http_login"}:
        raise PerformanceError("Choose public, Bearer, or HTTP login authentication.")
    if auth_mode != "public" and origin.startswith("http://") and not is_local_origin(origin):
        raise PerformanceError("Use an HTTPS origin when the target needs a token or login; credentials must not travel in clear text.")
    login = validate_login(value.get("login")) if auth_mode == "http_login" else {}
    params = value.get("route_params") if isinstance(value.get("route_params"), dict) else {}
    route_params: dict[str, dict[str, str]] = {}
    for template, values in list(params.items())[:100]:
        if isinstance(template, str) and template.startswith("/") and len(template) <= 2048 and isinstance(values, dict):
            route_params[template] = {str(k)[:64]: str(v)[:200] for k, v in list(values.items())[:20]
                                      if isinstance(v, (str, int)) and str(v) != ""}
    disposable = value.get("disposable") is True
    reset_path = value.get("reset_path")
    reset_path = validate_route(str(reset_path).strip()) if disposable and reset_path not in (None, "") else None
    return {"name": name, "origin": origin, "host_override": validate_host_override(value.get("host_override"), origin),
            **validate_workload(value), "auth_mode": auth_mode, "login": login,
            "thresholds": validate_thresholds(value.get("thresholds")), "route_params": route_params,
            # Live checks (live-target-evidence spec): writes only to a target marked disposable, after its reset path.
            "disposable": disposable, "reset_path": reset_path,
            "browser_hosts": _validate_browser_hosts(value.get("browser_hosts")),
            "browser_pages": _validate_browser_pages(value.get("browser_pages")),
            # Readiness and revision (clauses 6a-6f): checked before any probe.
            "health_path": (validate_route(str(value["health_path"]).strip())
                            if value.get("health_path") not in (None, "") else None),
            "revision_check": _validate_revision_check(value.get("revision_check"))}


class TargetStore(LiveTargetStore):
    """Saves targets; ``LiveTargetStore`` reads and removes them."""

    def save_target(self, user_id: str, project_id: str, payload: Any) -> dict:
        config = validate_target(payload)
        user_key = self._user_key(user_id)
        target_id = payload.get("target_id") if isinstance(payload, dict) else None
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = None
            if target_id:
                existing = db.execute("SELECT * FROM performance_targets WHERE user_key=? AND target_id=? AND project_id IN (?, '')",
                                      (user_key, str(target_id), project_id)).fetchone()
                if existing is None:
                    raise PerformanceError("The performance target was not found. Reload and retry.")
            clash = db.execute("SELECT target_id FROM performance_targets WHERE user_key=? AND project_id=? AND name=?",
                               (user_key, project_id, config["name"])).fetchone()
            if clash and clash["target_id"] != target_id:
                raise PerformanceError(f"A target named {config['name']!r} already exists in this project. Choose another name.")
            target_id = str(target_id or uuid4())
            stored = {key: value for key, value in config.items() if key not in {"name", "origin"}}
            # The ownership statement is recorded here, never taken from the payload, and lapses when the origin changes.
            previous = json.loads(existing["config_json"]).get("ownership") if existing else None
            statement = payload.get("ownership_statement") if isinstance(payload, dict) else None
            if statement is True:
                stored["ownership"] = {"recorded_by": user_id, "recorded_at": now, "origin": config["origin"]}
            elif statement is None and isinstance(previous, dict) and previous.get("origin") == config["origin"]:
                stored["ownership"] = previous
            else:
                stored["ownership"] = None
            db.execute("""INSERT INTO performance_targets (target_id,user_key,project_id,name,origin,config_json,updated_at)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(target_id) DO UPDATE SET project_id=excluded.project_id, name=excluded.name,
                origin=excluded.origin, config_json=excluded.config_json, updated_at=excluded.updated_at""",
                       (target_id, user_key, project_id, config["name"], config["origin"],
                        json.dumps(stored, separators=(",", ":")), now))
            row = db.execute("SELECT * FROM performance_targets WHERE target_id=?", (target_id,)).fetchone()
        return self._target(row)
