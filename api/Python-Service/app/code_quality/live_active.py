"""Level 2 active probes on disposable targets: reset, write confirmation and login attempt limits.

Contract: @.archcore/code-quality/live-target-evidence.spec.md clauses 20-22. Level 2 runs only on a target the
developer marked disposable (``live.prepare`` refuses otherwise), and ``LiveSession.request`` refuses any write
to a target that is not. Write probes carry no credentials and an empty form body; login attempts use a
random user name and password that cannot exist.
"""
from __future__ import annotations

import re
import secrets
from typing import Any
from urllib.parse import urlencode

from code_quality.live import LiveSession
from code_quality.live_checks import (CONFIRMED, NOT_REPRODUCED, NOT_TESTED, _fill, _looks_like_login,
                                      _redirects_to_login, _route_findings, confirm, live_finding)

LOGIN_ATTEMPTS = 20           # [assumption] spec clause 22
LIMIT_MESSAGE = re.compile(rb"too many (\w+ )?(attempts|requests)|rate.?limit", re.I)
SLOWED_FACTOR = 3.0           # an attempt this many times slower than the first ones counts as slowed
MAX_WRITE_PROBES = 40
MAX_LOGIN_ROUTES = 3
CSRF_STATUSES = {419}         # a missing CSRF token: the request never reached the handler
_LOGIN_PATH = re.compile(r"(?i)/(log-?in|sign-?in|auth/log-?in|session)$")
_FORM = {"Content-Type": "application/x-www-form-urlencoded"}


def reset(session: LiveSession, context: dict[str, Any], result: dict[str, Any]) -> None:
    """Clause 20: call the reset path once before any write probe."""
    plan = session.plan
    if plan["level"] < 2 or not plan.get("reset_path"):
        return
    response = session.request("POST", plan["reset_path"], probe="reset", headers=_FORM, body=b"")
    result["reset"] = {"path": plan["reset_path"], "status": response.get("status")}
    context["reset_ok"] = response.get("status") is not None and response["status"] < 400


def write_routes(session: LiveSession, context: dict[str, Any], result: dict[str, Any]) -> None:
    """Clause 21: send the state-changing methods skipped below level 2, without credentials."""
    if session.plan["level"] < 2:
        return
    sent = 0
    for decision, evidence_id in _route_findings(context):
        method = decision["method"]
        if method in {"GET", "HEAD", "ANY", "OPTIONS"}:
            continue
        route = decision["path"]
        if sent >= MAX_WRITE_PROBES:
            confirm(result, evidence_id, NOT_TESTED, "budget", method=method, route=route)
            continue
        path = _fill(route, (session.plan.get("route_params") or {}).get(route))
        if path is None:
            confirm(result, evidence_id, NOT_TESTED, "no_route_mapping", method=method, route=route)
            continue
        response = session.request(method, path, probe="unprotected-write", route=route, headers=_FORM, body=b"")
        sent += 1
        status = response.get("status")
        if status is None:
            confirm(result, evidence_id, NOT_TESTED, "target_unreachable", method=method, route=route)
        elif status in CSRF_STATUSES:
            confirm(result, evidence_id, NOT_TESTED, "csrf_required", method=method, route=route, status=status)
        elif status in (401, 403) or (300 <= status < 400 and _redirects_to_login(response)) or _looks_like_login(response):
            confirm(result, evidence_id, NOT_REPRODUCED, method=method, route=route, status=status)
        elif 200 <= status < 400 or status == 422:
            # 422: the handler validated the empty body, so the request passed every guard.
            confirm(result, evidence_id, CONFIRMED, method=method, route=route, status=status)
        else:
            confirm(result, evidence_id, NOT_TESTED, "inconclusive_response", method=method, route=route, status=status)


def login_routes(plan: dict[str, Any], context: dict[str, Any]) -> list[str]:
    """The target's own login path first, then POST routes whose path names a login (clause 22)."""
    routes: list[str] = []
    login = plan.get("auth") or {}   # HTTP login settings sit beside the credentials
    if login.get("login_path"):
        routes.append(login["login_path"])
    for decision in (context.get("planning") or {}).get("routes") or []:
        if decision.get("method") in {"POST", "ANY"} and "{" not in decision["path"] and _LOGIN_PATH.search(decision["path"]):
            routes.append(decision["path"])
    return list(dict.fromkeys(routes))[:MAX_LOGIN_ROUTES]


def attempt_limits(session: LiveSession, context: dict[str, Any], result: dict[str, Any]) -> None:
    """Clause 22: a bounded series of failed logins; a Security finding (CWE-307) when none is refused or slowed."""
    plan = session.plan
    if plan["level"] < 2:
        return
    login = plan.get("auth") or {}
    user_field = login.get("username_field") or "email"
    password_field = login.get("password_field") or "password"
    checked = result.setdefault("attempt_limits", [])
    for route in login_routes(plan, context):
        user = f"devassistant-{secrets.token_hex(6)}@example.invalid"
        statuses, times = [], []
        refused = False
        for _attempt in range(LOGIN_ATTEMPTS):
            body = urlencode({user_field: user, password_field: secrets.token_hex(12)}).encode()
            response = session.request("POST", route, probe="attempt-limit", route=route, headers=_FORM, body=body)
            status = response.get("status")
            statuses.append(status)
            times.append(float(response.get("elapsed_ms") or 0))
            if status is not None and status >= 500:   # a broken login handler proves nothing about limits
                # Except when it says it is limiting: a limiter whose 429 the app turned into a server error.
                refused = len(statuses) > 1 and bool(LIMIT_MESSAGE.search(bytes(response.get("body") or b"")))
                break
            if status in (423, 429) or any(key == "retry-after" for key, _ in response.get("headers") or []):
                refused = True
                break
        first = sorted(times[:3])[len(times[:3]) // 2] if times else 0
        slowed = bool(first) and any(value >= SLOWED_FACTOR * first and value - first >= 500 for value in times[3:])
        csrf = statuses and all(status in CSRF_STATUSES for status in statuses)
        entry = {"route": route, "attempts": len(statuses), "refused": refused, "slowed": slowed}
        if csrf:
            entry["reason"] = "csrf_required"
        elif statuses and statuses[-1] is not None and statuses[-1] >= 500:
            entry["reason"] = "refused_with_server_error" if refused else "login_error"
        elif None in statuses:
            entry["reason"] = "target_unreachable"
        elif not refused and not slowed:
            result["findings"].append(live_finding(
                "live-no-login-attempt-limit", "security", "error",
                f"POST {route} accepted {len(statuses)} failed logins in a row without refusing or slowing them "
                "(CWE-307). Limit login attempts per account and per client.",
                method="POST", route=route, level=plan["level"], extra={"cwe": "CWE-307", "attempts": len(statuses)}))
        checked.append(entry)


def stages() -> list:
    return [reset, write_routes, attempt_limits]
