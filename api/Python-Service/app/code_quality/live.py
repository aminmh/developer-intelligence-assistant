"""The optional live part of a Code Quality assessment.

Contract: @.archcore/code-quality/live-target-evidence.spec.md. Decision:
@.archcore/code-quality/assessment-includes-live-target-evidence.adr.md. The app never builds or
starts project code: the live part only sends HTTP to a saved target the developer runs, through the
benchmark origin validation, DNS pinning and auth modes (@api/Python-Service/app/code_quality/performance.py),
and sends methods other than GET, HEAD and OPTIONS only to a target marked disposable.

The part runs after static evidence and before category reviews. It has its own time and request
limits, a per-target rate limit, and stops when the assessment is cancelled. Every request carries
``X-DevAssistant-Benchmark: <live run id>`` so its spans can be attributed (clause 10). Checks and
probes are stages that run on one session; the report keeps summaries only, never bodies, tokens,
cookies or credentials (clause 41).
"""
from __future__ import annotations

import http.client
import json
import string
import time
from typing import Any, Callable, Iterable

from urllib.parse import urlsplit
from uuid import uuid4

from code_quality import run_progress

LEVELS = (0, 1, 2)
DEFAULT_LEVEL = 1
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
SLASH_PROBES = {"unprotected-route", "unprotected-write"}
OUTCOMES = ("completed", "partial", "unavailable", "not_run")
LIVE_PROBES_VERSION = "live-probes-1"
USER_AGENT = "DevAssistant-LiveChecks/1"
RUN_HEADER = "X-DevAssistant-Benchmark"
# [assumption] Limits of live spec clauses 8 and 9, to confirm (plan Phase 0). The level 2 request limit
# counts only requests this process sends; ZAP and Schemathesis keep their own limits in the scanner container.
TIME_LIMIT_SECONDS = {0: 300, 1: 300, 2: 900}
REQUEST_LIMIT = {0: 300, 1: 300, 2: 600}
RATE_PER_SECOND = 5
REQUEST_TIMEOUT_S = 10
# Failure clause 8: passive checks read the headers and the first bytes of a response.
MAX_READ_BYTES = 64 * 1024
MAX_LOGGED_REQUESTS = 1000
MAX_NOT_SENT = 200
MAX_OBSERVATIONS = 400
# Clauses 6b-6e: readiness tries before any probe, and the running commit compared with the assessed one.
READY_TRIES = 3   # [assumption] 3 tries, 2 s apart, counted in the live time limit
READY_WAIT_SECONDS = 2
GATEWAY_STATUSES = frozenset({502, 503, 504})
REVISION_STATES = ("verified", "mismatch", "not_declared", "not_reported")


def _is_commit(value: str | None) -> bool:
    return bool(value) and 7 <= len(value) <= 64 and all(ch in string.hexdigits for ch in value)


class LiveError(ValueError):
    """A live part cannot start; the message is safe to show."""


class LiveCancelled(Exception):
    """The user cancelled the assessment while its live part ran (failure clause 7)."""


class LiveLimitReached(Exception):
    """The live part reached its time or request limit (failure clause 5)."""

    def __init__(self, limit: str):
        super().__init__(limit)
        self.limit = limit


class WriteRefused(RuntimeError):
    """A stage asked to send a write method to a target not marked disposable; it is never sent."""


# --- start validation (clauses 1-4) ---------------------------------------------------------------------

def parse_level(value: Any) -> int:
    if value in (None, ""):
        return DEFAULT_LEVEL
    if isinstance(value, bool) or not isinstance(value, (int, str)) or str(value) not in {str(level) for level in LEVELS}:
        raise LiveError("Choose live-check level 0 (passive), 1 (safe probes) or 2 (active testing).")
    return int(value)


def prepare(target: dict[str, Any] | None, level: Any, *, bearer_token: str | None = None,
            login_credentials: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate a live start before any run is claimed; returns the live plan.

    The plan holds credentials for the run and must never be persisted; ``provenance`` gives what a report keeps.
    """
    from code_quality.performance import _auth_config, ownership_statement
    from infra.target_settings import validate_login
    from infra.live_targets import (
        PerformanceError, is_local_origin, request_target, validate_host_override, validate_origin,
    )

    if target is None:
        raise LookupError("The live-check target was not found for this project.")
    if target.get("unassigned"):
        raise LiveError("Save this target under the current project before using it for live checks.")
    level = parse_level(level)
    try:
        origin = validate_origin(target.get("origin"))
        auth_mode = target.get("auth_mode", "public")
        if auth_mode != "public" and origin.startswith("http://") and not is_local_origin(origin):
            raise LiveError("Use an HTTPS origin when the target needs a token or login; credentials must not travel in clear text.")
        if ownership_statement({**target, "origin": origin}) is None:
            raise LiveError(f"Record that you own or are authorized to test {target.get('name') or origin} "
                            "before running live checks against it.")
        if level == 2 and not target.get("disposable"):
            raise LiveError("Level 2 (active testing) sends writes and attacks; it needs a target marked disposable.")
        if (auth_mode == "bearer" and not bearer_token) or (auth_mode == "http_login" and not login_credentials):
            # Nothing to authenticate with yet: the run pauses and asks the developer (live_auth).
            auth = {**(validate_login(target.get("login")) if auth_mode == "http_login" else {}),
                    "mode": auth_mode, "missing": True}
        else:
            auth = _auth_config(target, bearer_token, login_credentials)
        # A host override addresses the requests to the app's own host name; ownership stays tied to the saved origin.
        request_origin, pinned = request_target(origin, validate_host_override(target.get("host_override"), origin))
    except PerformanceError as exc:
        raise LiveError(str(exc)) from exc
    return {"target_id": target["target_id"], "name": target.get("name") or origin, "origin": request_origin, "pinned": pinned,
            "level": level, "disposable": bool(target.get("disposable")),
            "reset_path": target.get("reset_path") if target.get("disposable") else None,
            "auth_mode": auth_mode, "auth": auth, "thresholds": dict(target.get("thresholds") or {}),
            "workload": {key: target[key] for key in ("executor", "virtual_users", "duration_seconds", "think_time_ms",
                                                      "warmup_seconds", "rate_per_second", "max_virtual_users", "stages")
                         if key in target},
            "browser_hosts": list(target.get("browser_hosts") or []),
            "browser_pages": list(target.get("browser_pages") or []),
            "health_path": target.get("health_path") or None,
            "revision_check": dict(target["revision_check"]) if isinstance(target.get("revision_check"), dict) else None,
            "route_params": dict(target.get("route_params") or {}),
            "ownership": {key: (target.get("ownership") or {}).get(key) for key in ("recorded_at",)}}


# --- transport ------------------------------------------------------------------------------------------

def send(origin: str, pinned: str | None, method: str, path: str, headers: dict[str, str],
         timeout: float = REQUEST_TIMEOUT_S, body: bytes | None = None) -> dict[str, Any]:
    """One request, no redirects followed; keeps headers and at most ``MAX_READ_BYTES``.

    Only level 2 write probes on disposable targets send a ``body``.
    """
    from infra.live_targets import PinnedHTTPS

    parts = urlsplit(origin)
    host, port = parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80)
    if parts.scheme == "https":
        conn: http.client.HTTPConnection = PinnedHTTPS(host, port, pinned or host, timeout)
    else:
        conn = http.client.HTTPConnection(pinned or host, port, timeout=timeout)
    started = time.monotonic()
    try:
        conn.request(method, path, body=body, headers={"Host": parts.netloc, **headers})
        response = conn.getresponse()
        body = b"" if method == "HEAD" else response.read(MAX_READ_BYTES + 1)
        return {"status": response.status, "headers": [(k.lower(), v) for k, v in response.getheaders()],
                "body": body[:MAX_READ_BYTES], "truncated": len(body) > MAX_READ_BYTES, "error": None,
                "elapsed_ms": round((time.monotonic() - started) * 1000, 1)}
    except (OSError, http.client.HTTPException) as exc:
        return {"status": None, "headers": [], "body": b"", "truncated": False,
                "error": f"{type(exc).__name__}: {str(exc)[:200]}", "elapsed_ms": None}
    finally:
        conn.close()


# --- session --------------------------------------------------------------------------------------------

class LiveSession:
    """Every request of one live part: limits, rate, cancellation, the run header and the request log."""

    def __init__(self, plan: dict[str, Any], *, run_id: str, cancel_requested: Callable[[], bool] = lambda: False,
                 sender: Callable[..., dict[str, Any]] | None = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.plan = plan
        self.run_id = run_id
        self.cancel_requested = cancel_requested
        self.sender = sender or send
        self.clock = clock
        self.sleep = sleep
        self.time_limit = TIME_LIMIT_SECONDS[plan["level"]]
        self.request_limit = REQUEST_LIMIT[plan["level"]]
        self.started = clock()
        self.last_sent: float | None = None
        self.requests = 0
        self.log: list[dict[str, Any]] = []
        self.not_sent: list[dict[str, str]] = []
        # Responses as received (headers and first bytes), for passive checks; kept in memory only.
        self.observations: list[dict[str, Any]] = []

    def elapsed(self) -> float:
        return self.clock() - self.started

    def check(self) -> None:
        """Stop on cancellation or at the time limit; stages call this between their own steps."""
        if self.cancel_requested():
            raise LiveCancelled()
        if self.elapsed() >= self.time_limit:
            raise LiveLimitReached("time")

    def request(self, method: str, path: str, *, probe: str, headers: dict[str, str] | None = None,
                route: str | None = None, body: bytes | None = None, login: bool = False) -> dict[str, Any]:
        """Send one request; raises ``WriteRefused`` for a write to a target not marked disposable."""
        method = method.upper()
        # The one write allowed everywhere: the benchmark login flow's POST to the target's own login path (clause 19).
        own_login = login and method == "POST" and path == (self.plan.get("auth") or {}).get("login_path")
        if method not in SAFE_METHODS and not self.plan.get("disposable") and not own_login:
            raise WriteRefused(f"{method} {path} on a target not marked disposable")
        self.check()
        if self.requests >= self.request_limit:
            raise LiveLimitReached("requests")
        if self.last_sent is not None:  # clause 9: rate-limit probes per target
            wait = 1 / RATE_PER_SECOND - (self.clock() - self.last_sent)
            if wait > 0:
                self.sleep(wait)
        self.last_sent = self.clock()
        self.requests += 1
        sent_headers = {"User-Agent": USER_AGENT, **(headers or {}), RUN_HEADER: self.run_id}
        response = (self.sender(self.plan["origin"], self.plan.get("pinned"), method, path, sent_headers, body=body)
                    if body is not None else
                    self.sender(self.plan["origin"], self.plan.get("pinned"), method, path, sent_headers))
        if len(self.log) < MAX_LOGGED_REQUESTS:
            self.log.append({"method": method, "path": path[:300], "probe": probe, "status": response.get("status"),
                             "elapsed_ms": response.get("elapsed_ms")})
        if response.get("status") is not None and len(self.observations) < MAX_OBSERVATIONS:
            self.observations.append({"method": method, "path": path, "route": route or path.split("?", 1)[0],
                                      "probe": probe, **response})
        # A route indexed without its trailing slash answers with a redirect to it: probe the route itself.
        if probe in SLASH_PROBES and _adds_slash(path, response):
            bare, mark, query = path.partition("?")
            return self.request(method, f"{bare}/{mark}{query}", probe=probe, headers=headers,
                                route=route or bare, body=body, login=login)
        return response

    def skip(self, probe: str, reason: str) -> None:
        if len(self.not_sent) < MAX_NOT_SENT:
            self.not_sent.append({"probe": probe, "reason": reason})


def _adds_slash(path: str, response: dict[str, Any]) -> bool:
    """A permanent redirect whose target is this path plus a trailing slash. Only the path is read: the next
    request goes to the target's origin whatever host or scheme the redirect names."""
    bare = path.split("?", 1)[0]
    if response.get("status") not in (301, 308) or bare.endswith("/"):
        return False
    return urlsplit(_header(response, "location") or "").path == f"{bare}/"


# --- readiness and revision (clauses 6b-6e) --------------------------------------------------------------

def _ready(plan: dict[str, Any], status: int | None) -> bool:
    if status is None:
        return False
    if plan.get("health_path"):
        return 200 <= status < 300
    return status not in GATEWAY_STATUSES


def readiness(session: LiveSession) -> dict[str, Any]:
    """GET the health path, or ``/``, up to ``READY_TRIES`` times; returns the last response with ``ready``."""
    path = session.plan.get("health_path") or "/"
    response: dict[str, Any] = {}
    for attempt in range(READY_TRIES):
        if attempt:
            session.check()
            session.sleep(READY_WAIT_SECONDS)
        response = session.request("GET", path, probe="readiness")
        if _ready(session.plan, response.get("status")):
            return {**response, "ready": True}
    return {**response, "ready": False}


def commits_match(running: str | None, assessed: str | None) -> bool:
    """Both hexadecimal, at least 7 characters, and one a prefix of the other, ignoring case (clause 6c)."""
    if not _is_commit(running) or not _is_commit(assessed):
        return False
    running, assessed = running.lower(), assessed.lower()
    return running.startswith(assessed) or assessed.startswith(running)


def _header(response: dict[str, Any], name: str) -> str | None:
    name = name.lower()
    return next((str(value).strip() for key, value in response.get("headers") or [] if key == name), None)


def _json_field(response: dict[str, Any], field: str) -> str | None:
    try:
        value = json.loads(bytes(response.get("body") or b"").decode("utf-8", "replace"))
    except ValueError:
        return None
    item = value.get(field) if isinstance(value, dict) else None
    return item.strip() if isinstance(item, str) else None


def running_revision(session: LiveSession, ready: dict[str, Any], assessed: str | None) -> dict[str, Any]:
    """Read the commit the target reports and compare it with the assessed revision's commit."""
    check = session.plan.get("revision_check")
    if not check:
        return {"state": "not_declared", "running": None, "assessed": assessed}
    if check.get("kind") == "header":
        running = _header(ready, check["header"])
    else:
        running = _json_field(session.request("GET", check["path"], probe="revision"), check["field"])
    if not _is_commit(running):
        return {"state": "not_reported", "running": None, "assessed": assessed}
    state = "verified" if commits_match(running, assessed) else "mismatch"
    return {"state": state, "running": running.lower(), "assessed": assessed}


# --- running --------------------------------------------------------------------------------------------

Stage = Callable[[LiveSession, dict[str, Any], dict[str, Any]], None]


def new_run_id() -> str:
    """UUID-shaped: the collector keeps only such ids on spans (benchmarks ADR, decision 7)."""
    return str(uuid4())


def run(plan: dict[str, Any], context: dict[str, Any], *, run_id: str | None = None,
        cancel_requested: Callable[[], bool] = lambda: False, stages: Iterable[Stage] = (),
        sender: Callable[..., dict[str, Any]] | None = None, clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        finalize: Callable[[dict[str, Any], dict[str, Any], str], None] | None = None) -> dict[str, Any]:
    """Run the live part's stages; raises ``LiveCancelled`` and otherwise always returns a result.

    ``context`` carries the static evidence stages plan from (findings, routes, capabilities). A stage
    appends live findings and confirmation states to the shared result. An unreachable target, a limit
    or a failing stage never fails the assessment (clause 6 of the decision): the outcome says what happened.
    """
    run_progress.step("Live checks", "Waiting for the target to be ready")
    session = LiveSession(plan, run_id=run_id or plan.get("run_id") or new_run_id(), cancel_requested=cancel_requested, sender=sender,
                          clock=clock, sleep=sleep)
    result: dict[str, Any] = {"findings": [], "confirmations": {}, "stages": []}
    outcome, reason = "completed", None
    try:
        ready = readiness(session)
        revision = (running_revision(session, ready, context.get("commit_sha")) if ready["ready"]
                    else {"state": None, "running": None, "assessed": context.get("commit_sha")})
        result["revision"] = revision
        if not ready["ready"] and ready.get("status") is None:
            outcome, result["not_tested_reason"] = "unavailable", "target_unreachable"
            reason = f"The target could not be reached: {ready.get('error') or 'no response'}."
        elif not ready["ready"]:
            outcome, result["not_tested_reason"] = "unavailable", "target_unhealthy"
            reason = (f"The target was not ready: {ready.get('status')} from "
                      f"{session.plan.get('health_path') or '/'} after {READY_TRIES} tries.")
        elif revision["state"] == "mismatch":  # clause 6d: no further request
            outcome, result["not_tested_reason"] = "unavailable", "revision_mismatch"
            reason = (f"The target runs commit {revision['running'][:12]}, not the assessed commit "
                      f"{str(revision['assessed'] or '')[:12]}; live checks did not run.")
        else:
            context = {**context, "root_response": ready}
            stages = list(stages)
            for index, stage in enumerate(stages):
                name = getattr(stage, "__name__", "stage")
                run_progress.step("Live checks", name.replace("_", " ").capitalize(), 100 * index / len(stages))
                try:
                    stage(session, context, result)
                    # A scanner that could not run records why and returns; its step did not complete.
                    entry = result.get("scanners", {}).get(name) or {}
                    status = entry.get("status", "completed")
                    result["stages"].append({"name": name, "status": status} if status == "completed" else
                                            {"name": name, "status": status, "reason": entry.get("reason")})
                except (LiveCancelled, LiveLimitReached):
                    result["stages"].append({"name": name, "status": "stopped"})
                    raise
                except WriteRefused as exc:  # a stage bug; never sent, recorded so tests and reviews see it
                    session.skip(name, f"write refused: {exc}")
                    result["stages"].append({"name": name, "status": "failed", "reason": "write_refused"})
                except Exception as exc:  # noqa: BLE001 — one failing stage must not end the others
                    result["stages"].append({"name": name, "status": "failed", "reason": type(exc).__name__})
            if any(stage["status"] == "failed" for stage in result["stages"]):
                outcome, reason = "partial", "A live check failed; the results of the others are kept."
    except LiveLimitReached as exc:
        outcome = "partial"
        reason = ("The live part reached its time limit." if exc.limit == "time"
                  else "The live part reached its request limit.")
    if finalize is not None:  # clause 34: what could have been tested but was not, and why
        finalize(context, result, outcome)
    result.setdefault("benchmark", None)
    result.setdefault("runtime", None)
    result.setdefault("scanners", {})
    recorded = provenance(plan, session, outcome=outcome, reason=reason)
    recorded["tool_versions"].update({tool: entry["version"] for tool, entry in result["scanners"].items()
                                      if entry.get("version")})
    blocked = [entry.get("blocked") or {} for entry in result["scanners"].values()]
    blocked.append((result.get("browser") or {}).get("blocked") or {})
    recorded["blocked"] = {"requests": sum(int(item.get("requests") or 0) for item in blocked),
                           "hosts": sum(int(item.get("hosts") or 0) for item in blocked)}
    recorded["revision"] = result.get("revision")
    recorded["audited_pages"] = result.get("audited_pages") or []
    recorded["lighthouse"] = result.get("lighthouse")
    if (result.get("lighthouse") or {}).get("version"):
        recorded["tool_versions"]["lighthouse"] = result["lighthouse"]["version"]
    return {**result, "outcome": outcome, "reason": reason, "provenance": recorded}


def _k6_version(plan: dict[str, Any]) -> dict[str, str]:
    if not plan.get("benchmark"):
        return {}
    from code_quality.performance import K6_VERSION

    return {"k6": K6_VERSION}


def provenance(plan: dict[str, Any], session: LiveSession | None, *, outcome: str, reason: str | None) -> dict[str, Any]:
    """What a report keeps about its live part (clause 39); comparisons read it (clause 43). No credentials."""
    return {"run_id": session.run_id if session else None, "target_id": plan.get("target_id"),
            "target_name": plan.get("name"), "origin": plan.get("origin"), "level": plan.get("level"),
            "health_path": plan.get("health_path"), "revision": None,
            "disposable": bool(plan.get("disposable")), "auth_mode": plan.get("auth_mode"),
            "workload": plan.get("workload") or {}, "budgets": plan.get("thresholds") or {},
            "tool_versions": {"live_probes": LIVE_PROBES_VERSION, **_k6_version(plan)},
            "limits": {"seconds": TIME_LIMIT_SECONDS.get(plan.get("level"), 0),
                       "requests": REQUEST_LIMIT.get(plan.get("level"), 0), "rate_per_second": RATE_PER_SECOND},
            "requests": session.requests if session else 0,
            "probes": len({entry["probe"] for entry in session.log}) if session else 0,
            "not_sent": list(session.not_sent) if session else [],
            "request_log": list(session.log) if session else [],
            "audited_pages": [], "lighthouse": None,
            "blocked": {"requests": 0, "hosts": 0},
            "seconds": round(session.elapsed(), 1) if session else 0.0,
            "outcome": outcome, "reason": reason}


def not_run(plan: dict[str, Any], reason: str) -> dict[str, Any]:
    """The live part was chosen but did not run (for example, it failed before its first request)."""
    return {"findings": [], "confirmations": {}, "stages": [], "outcome": "not_run", "reason": reason,
            "provenance": provenance(plan, None, outcome="not_run", reason=reason)}


def stages_for(plan: dict[str, Any]) -> list[Stage]:
    """The checks and probes of the plan's level, in order; passive checks read every response last."""
    from code_quality import live_checks

    return live_checks.stages(plan["level"])
