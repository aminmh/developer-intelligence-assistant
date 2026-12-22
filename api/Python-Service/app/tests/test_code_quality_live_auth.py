"""The live part pauses for authentication: what it asks for, what it tries and what it keeps. No sockets."""
import json
import threading
import time

import pytest

import code_quality.live as live
import code_quality.live_auth as live_auth

RUN = "asr_" + "a" * 32
TOKEN = "good-token"


class App:
    """``/me`` needs the Bearer token; ``/login`` answers with it, or 500 when ``broken``."""

    def __init__(self, broken=False):
        self.broken, self.sent = broken, []

    def __call__(self, origin, pinned, method, path, headers, body=None):
        self.sent.append((method, path, headers.get("Authorization"), body))
        status, content = 200, b"{}"
        if path == "/me" and headers.get("Authorization") != f"Bearer {TOKEN}":
            status = 401
        if path == "/login" and method == "POST":
            status, content = ((500, b"<title>Boom: secret-pw</title>") if self.broken
                               else (200, json.dumps({"data": {"token": TOKEN}}).encode()))
        return {"status": status, "headers": [], "body": content, "truncated": False, "error": None, "elapsed_ms": 1.0}


def _plan(mode="bearer", auth=None):
    return {"level": 1, "origin": "http://host.docker.internal:8080", "pinned": None, "disposable": False, "name": "local",
            "auth_mode": mode, "auth": auth or {"mode": mode, "missing": True}, "assessment_run_id": RUN,
            "benchmark": {"routes": [{"path": "/me", "template": "/me"}]}}


def _start(plan, app, cancel=lambda: False):
    """Run only the authenticate stage on its own thread, as an assessment would."""
    session = live.LiveSession(plan, run_id="r", sender=app, sleep=lambda _s: None, cancel_requested=cancel)
    result, errors = {}, []

    def work():
        try:
            live_auth.authenticate(session, {}, result)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return session, result, errors, thread


def _waiting():
    for _ in range(200):
        request = live_auth.broker.pending(RUN)
        if request:
            return request
        time.sleep(0.01)
    raise AssertionError("the run never asked for authentication")


def test_an_accepted_token_resumes_the_run_and_a_refused_one_keeps_it_waiting():
    plan, app = _plan(), App()
    _session, result, errors, thread = _start(plan, app)
    assert "none is saved" in _waiting()["reason"]
    refused = live_auth.broker.submit(RUN, {"method": "bearer", "token": "wrong"})
    assert not refused["ok"] and "/me" in refused["message"] and _waiting()
    assert live_auth.broker.submit(RUN, {"method": "bearer", "token": TOKEN})["ok"]
    thread.join(5)
    assert not errors and plan["auth"] == {"mode": "bearer", "token": TOKEN}
    assert result["authentication"] == {"outcome": "authenticated", "mode": "bearer"}
    assert live_auth.broker.pending(RUN) is None


def test_a_login_that_fails_shows_what_the_app_said_and_a_token_login_becomes_bearer():
    answer = live_auth.parse_answer({"method": "login", "login_path": "/login", "username_field": "email",
                                     "password_field": "password", "token_field": "data.token",
                                     "username": "dev@example.test", "password": "secret-pw"})
    plan, app = _plan("http_login", {"mode": "http_login", "missing": True, "login_path": "/old"}), App(broken=True)
    _session, _result, errors, thread = _start(plan, app)
    _waiting()
    assert not any(sent[0] == "POST" for sent in app.sent)  # nothing is sent before the developer asks
    failed = live_auth.broker.submit(RUN, answer)
    assert failed["status"] == 500 and "Boom" in failed["message"] and "secret-pw" not in failed["message"]
    app.broken = False
    assert live_auth.broker.submit(RUN, answer)["ok"]
    thread.join(5)
    assert not errors and plan["auth_mode"] == "bearer" and plan["auth"]["token"] == TOKEN
    assert json.loads(app.sent[-2][3]) == {"email": "dev@example.test", "password": "secret-pw"}


def test_skipping_marks_the_authentication_missing():
    plan = _plan()
    _session, result, _errors, thread = _start(plan, App())
    _waiting()
    assert live_auth.broker.submit(RUN, {"method": "skip"})["ok"]
    thread.join(5)
    assert plan["auth"]["missing"] and result["authentication"]["outcome"] == "skipped"
    with pytest.raises(live_auth.AuthNotWaiting):
        live_auth.broker.submit(RUN, {"method": "skip"})


def test_cancelling_ends_the_wait():
    cancelled = threading.Event()
    _session, _result, errors, thread = _start(_plan(), App(), cancel=cancelled.is_set)
    _waiting()
    cancelled.set()
    thread.join(5)
    assert isinstance(errors[0], live.LiveCancelled) and live_auth.broker.pending(RUN) is None


def test_a_working_saved_token_and_an_open_public_target_do_not_ask():
    for plan in (_plan(auth={"mode": "bearer", "token": TOKEN}),
                 {**_plan("public", {"mode": "public"}), "benchmark": {"routes": [{"path": "/open"}]}}):
        _session, result, errors, thread = _start(plan, App())
        thread.join(5)
        assert not thread.is_alive() and not errors and "authentication" not in result


def test_a_public_target_that_refuses_a_route_asks():
    plan = _plan("public", {"mode": "public"})
    _session, _result, _errors, thread = _start(plan, App())
    assert "/me" in _waiting()["reason"]
    live_auth.broker.submit(RUN, {"method": "skip"})
    thread.join(5)


def test_answers_are_validated():
    for bad in ({}, {"method": "bearer", "token": "a b"}, {"method": "login", "login_path": "http://x/login"}):
        with pytest.raises(live_auth.AuthError):
            live_auth.parse_answer(bad)


def test_authentication_given_with_the_run_is_used_without_asking_and_asked_for_again_when_refused():
    plan = _plan()
    plan["auth_answer"] = live_auth.parse_answer({"method": "bearer", "token": TOKEN})
    _session, result, errors, thread = _start(plan, App())
    thread.join(5)
    assert not errors and result["authentication"]["outcome"] == "authenticated" and "auth_answer" not in plan
    assert plan["auth"] == {"mode": "bearer", "token": TOKEN}

    plan = _plan()
    plan["auth_answer"] = {"method": "bearer", "token": "wrong"}
    _session, _result, _errors, thread = _start(plan, App())
    assert "did not work" in _waiting()["reason"]
    live_auth.broker.submit(RUN, {"method": "skip"})
    thread.join(5)
    assert plan["auth"]["missing"]


def test_a_json_login_answered_with_a_cookie_logs_in_and_later_logins_send_json_too():
    from code_quality import performance
    from code_quality.live_browser import http_login

    def app(origin, pinned, method, path, headers, body=None):
        sent.append((method, headers.get("Content-Type"), body))
        return {"status": 200, "headers": [("set-cookie", "jwt=abc; Path=/; HttpOnly")], "body": b'{"message":"ok"}',
                "truncated": False, "error": None, "elapsed_ms": 1.0}

    sent = []
    plan = _plan()
    plan["auth_answer"] = live_auth.parse_answer({"method": "login", "login_path": "/login", "username_field": "email",
                                                  "password_field": "password", "username": "a@b.test", "password": "secret-pw"})
    session, result, errors, thread = _start(plan, app)
    thread.join(5)
    assert not errors and result["authentication"] == {"outcome": "authenticated", "mode": "http_login"}
    assert http_login(session) == {"jwt": "abc"}
    assert sent[-1][1] == "application/json" and json.loads(sent[-1][2])["email"] == "a@b.test"
    script = performance.build_script("https://shop.test", ["/me"], performance.validate_workload({}), plan["auth"])
    assert '"body":"json"' in script and "JSON.stringify(payload)" in script
