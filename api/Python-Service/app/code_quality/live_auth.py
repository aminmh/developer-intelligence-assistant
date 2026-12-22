"""Pause the live part when it needs authentication and let the developer authenticate against their own app.

The assessment thread blocks in ``Broker.wait``; the run status shows what it waits for; the developer's answer
(a Bearer token, or a login to try) is queued to that thread, which tries it against the target and replies.
Tokens and passwords stay in memory: never persisted, logged or reported.
"""
from __future__ import annotations

import json
import queue
import re
import threading
import time
from typing import Any
from urllib.parse import urlencode, urlsplit

from code_quality import run_progress

WAIT_SECONDS = 10 * 60          # no answer by then: continue without authentication
REPLY_SECONDS = 45
_POLL_SECONDS = 1.0
MAX_EXCERPT = 256
CHECK_ROUTES = 3
_FIELD = re.compile(r"^[A-Za-z0-9_.\[\]-]{1,128}$")


class AuthError(ValueError):
    """The submitted authentication is invalid; the message is safe to show."""


class AuthNotWaiting(LookupError):
    """The run is not waiting for authentication."""


class Broker:
    def __init__(self):
        self._lock = threading.Lock()
        self._waiting: dict[str, dict[str, Any]] = {}

    def open(self, run_id: str, request: dict[str, Any]) -> None:
        with self._lock:
            self._waiting[run_id] = {"request": request, "answers": queue.Queue(maxsize=1)}

    def close(self, run_id: str) -> None:
        with self._lock:
            entry = self._waiting.pop(run_id, None)
        if entry:  # a submit that raced the close must not hang
            while not entry["answers"].empty():
                _, reply = entry["answers"].get_nowait()
                reply.put({"ok": False, "message": "The assessment stopped waiting for authentication."})

    def pending(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._waiting.get(run_id)
            return dict(entry["request"]) if entry else None

    def next_answer(self, run_id: str, timeout: float):
        with self._lock:
            answers = self._waiting[run_id]["answers"]
        try:
            return answers.get(timeout=timeout)
        except queue.Empty:
            return None

    def submit(self, run_id: str, answer: dict[str, Any]) -> dict[str, Any]:
        """Hand the developer's answer to the waiting run and return what the target said."""
        reply: queue.Queue = queue.Queue(maxsize=1)
        with self._lock:
            entry = self._waiting.get(run_id)
            if entry is None:
                raise AuthNotWaiting("This assessment is not waiting for authentication.")
            try:
                entry["answers"].put_nowait((answer, reply))
            except queue.Full:
                raise AuthError("Another authentication attempt is still running.") from None
        try:
            return reply.get(timeout=REPLY_SECONDS)
        except queue.Empty:
            return {"ok": False, "message": "The target did not answer in time."}


broker = Broker()


def parse_answer(value: Any) -> dict[str, Any]:
    from code_quality.performance import PerformanceError, validate_route

    if not isinstance(value, dict) or value.get("method") not in {"bearer", "login", "skip"}:
        raise AuthError("Choose a Bearer token, a login form, or continue without authentication.")
    if value["method"] == "skip":
        return {"method": "skip"}
    if value["method"] == "bearer":
        token = value.get("token")
        token = token.strip().removeprefix("Bearer ").strip() if isinstance(token, str) else ""
        if not token or len(token) > 8192 or any(ord(ch) < 33 or ord(ch) > 126 for ch in token):
            raise AuthError("Enter a valid Bearer token.")
        return {"method": "bearer", "token": token}
    try:
        path = validate_route(str(value.get("login_path") or "").strip())
    except PerformanceError as exc:
        raise AuthError("The login path must be a relative path beginning with one slash.") from exc
    answer: dict[str, Any] = {"method": "login", "login_path": path,
                              "body": "form" if value.get("body") == "form" else "json"}
    for key, label in (("username_field", "username field"), ("password_field", "password field")):
        if not _FIELD.fullmatch(str(value.get(key) or "")):
            raise AuthError(f"Enter a valid {label} name.")
        answer[key] = str(value[key])
    answer["token_field"] = str(value.get("token_field") or "token").strip()[:128]
    for key, limit in (("username", 512), ("password", 4096)):
        if not isinstance(value.get(key), str) or not value[key] or len(value[key]) > limit:
            raise AuthError("Enter the username and password.")
        answer[key] = value[key]
    return answer


def _excerpt(response: dict[str, Any], secret: str = "") -> str:
    """A short, readable piece of an error answer: the message or page title, without what was sent."""
    text = (response.get("body") or b"")[:8192].decode("utf-8", "replace")
    title = re.search(r"(?is)<title>(.*?)</title>", text)
    if title:
        text = title.group(1)
    text = " ".join(re.sub(r"<[^>]+>", " ", text).split())
    if secret:
        text = text.replace(secret, "***")
    return re.sub(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", "***", text)[:MAX_EXCERPT]


def _rejected(response: dict[str, Any]) -> bool:
    return response.get("status") in (401, 403)


def _check_paths(plan: dict[str, Any]) -> list[str]:
    profile = plan.get("benchmark") or {}
    paths = [route["path"] for route in profile.get("routes") or []][:CHECK_ROUTES]
    check = (plan.get("auth") or {}).get("check_path")
    return [check, *paths] if check else paths


def _rejecting_path(session: Any, token: str | None) -> str | None:
    """The first checked route that refuses the request, with the token when one is given."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    for path in _check_paths(session.plan):
        if _rejected(session.request("GET", path, probe="auth-check", headers=headers)):
            return path
    return None


def _needed(session: Any) -> str | None:
    """Why the live part cannot go on without the developer authenticating; None when it can."""
    plan = session.plan
    mode, auth = plan.get("auth_mode", "public"), plan.get("auth") or {}
    if mode == "http_login":
        return "This target uses a login. Authenticate with your app to measure and audit what is behind it."
    if mode == "bearer":
        if not auth.get("token"):
            return "This target uses a Bearer token and none is saved."
        path = _rejecting_path(session, auth["token"])
        return f"The saved Bearer token was refused by {path}." if path else None
    path = _rejecting_path(session, None)
    return f"{path} refuses requests without authentication." if path else None


def _try_bearer(session: Any, answer: dict[str, Any]) -> dict[str, Any]:
    path = _rejecting_path(session, answer["token"])
    if path:
        return {"ok": False, "message": f"Your app refused this token on {path} (401 or 403)."}
    session.plan.update(auth_mode="bearer", auth={"mode": "bearer", "token": answer["token"]})
    return {"ok": True, "message": "Token accepted."}


def _try_login(session: Any, answer: dict[str, Any]) -> dict[str, Any]:
    from code_quality.live_browser import _cookies, _redirects_to_login, http_login

    plan = session.plan
    saved = dict(plan.get("auth") or {})
    fields = {answer["username_field"]: answer["username"], answer["password_field"]: answer["password"]}
    login = {**saved, "mode": "http_login", **{key: answer[key] for key in (
        "login_path", "username_field", "password_field", "username", "password")}}
    login.pop("missing", None)
    login.pop("body", None)
    if answer["body"] == "json":   # every later login is sent the same way
        login["body"] = "json"
    plan["auth"] = {**saved, "login_path": answer["login_path"]}  # the one write a live session allows
    ok = False
    try:
        if answer["body"] == "form" and login.get("csrf_mode") in {"field", "header"}:
            plan["auth"] = login
            jar = http_login(session)
            if jar is None:
                return {"ok": False, "message": "The login was refused, or no CSRF cookie was issued."}
            plan["auth_mode"], ok = "http_login", True
            return {"ok": True, "message": "Logged in."}
        body = (json.dumps(fields) if answer["body"] == "json" else urlencode(fields)).encode()
        content = "application/json" if answer["body"] == "json" else "application/x-www-form-urlencoded"
        response = session.request("POST", answer["login_path"], probe="login", login=True, body=body,
                                   headers={"Content-Type": content, "Accept": "application/json, text/html"})
        status = response.get("status")
        location = next((value for key, value in response.get("headers") or [] if key == "location"), "")
        back_to_form = (status is not None and 300 <= status < 400 and _redirects_to_login(response)
                        and urlsplit(location).path == answer["login_path"])
        if status is None or status >= 400 or back_to_form:
            said = _excerpt(response, answer["password"])
            return {"ok": False, "status": status, "message": (
                f"POST {answer['login_path']} answered {status}." if status else "The target did not answer.")
                + (f" {said}" if said else "")}
        try:
            token: Any = json.loads(response.get("body") or b"")
            for part in answer["token_field"].split("."):
                token = token[part]
        except (ValueError, KeyError, TypeError):
            token = None
        if isinstance(token, str) and token:
            result = _try_bearer(session, {"token": token})
            ok = result["ok"]
            return {**result, "status": status,
                    "message": "Logged in." if result["ok"] else "Logged in, but " + result["message"]}
        if any(_cookies(response).values()):   # the app keeps the session, or its token, in a cookie
            plan["auth"], plan["auth_mode"], ok = {**login, "csrf_mode": "none"}, "http_login", True
            return {"ok": True, "status": status, "message": "Logged in with a session cookie."}
        return {"ok": False, "status": status, "message": (
            f"The login answered {status} but no cookie was set and no token was found in '{answer['token_field']}'. "
            "Set the response field that holds the token.")}
    finally:
        if not ok:
            plan["auth"] = saved


def authenticate(session: Any, context: dict[str, Any], result: dict[str, Any]) -> None:
    """Live stage: before anything authenticated, wait for the developer when authentication is missing."""
    plan = session.plan
    run_id = plan.get("assessment_run_id")
    given = plan.pop("auth_answer", None)
    if plan["level"] == 0 or not run_id:
        return
    if given:  # given with the run: try it first, and ask only if the app does not accept it
        run_progress.step("Live checks", "Authenticating")
        said = (_try_bearer if given["method"] == "bearer" else _try_login)(session, given)
        if said["ok"]:
            result["authentication"] = {"outcome": "authenticated", "mode": plan.get("auth_mode", "public")}
            return
        reason = f"The authentication you gave before the run did not work. {said['message']}"
    else:
        reason = _needed(session)
    if reason is None:
        return
    auth = plan.get("auth") or {}
    request = {"reason": reason, "target_name": plan.get("name"), "origin": plan.get("origin"),
               "expires_at": int(time.time()) + WAIT_SECONDS,
               "login": {key: auth.get(key) for key in ("login_path", "username_field", "password_field")}}
    run_progress.step("Live checks", "Waiting for you to authenticate")
    started = session.clock()
    session.time_limit += WAIT_SECONDS
    broker.open(run_id, request)
    outcome = "not_answered"
    try:
        while session.clock() - started < WAIT_SECONDS:
            if session.cancel_requested():
                from code_quality.live import LiveCancelled

                raise LiveCancelled()
            item = broker.next_answer(run_id, _POLL_SECONDS)
            if item is None:
                continue
            answer, reply = item
            if answer["method"] == "skip":
                outcome = "skipped"
                reply.put({"ok": True, "message": "Continuing without authentication."})
                break
            try:
                said = (_try_bearer if answer["method"] == "bearer" else _try_login)(session, answer)
            except Exception:
                reply.put({"ok": False, "message": "The attempt failed. Check the values and retry."})
                raise
            reply.put(said)
            if said["ok"]:
                outcome = "authenticated"
                break
    finally:
        broker.close(run_id)
        session.time_limit -= WAIT_SECONDS - (session.clock() - started)
        if outcome != "authenticated":
            plan["auth"] = {**(plan.get("auth") or {}), "mode": plan.get("auth_mode", "public"), "missing": True}
        result["authentication"] = {"outcome": outcome, "mode": plan.get("auth_mode", "public")}
