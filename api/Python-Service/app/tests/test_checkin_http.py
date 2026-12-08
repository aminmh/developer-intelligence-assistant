"""Internal check-in routes (.archcore/check-in-calendar/check-in-calendar-mvp.plan.md, T6).

The web server checks project access and names the user in ``X-User-Id``; these routes trust only the
internal secret, like the Sentry routes.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from checkins import http
from checkins.store import CheckInStore

SECRET = "s" * 32


@pytest.fixture()
def client(tmp_path, monkeypatch):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    monkeypatch.setattr(http, "_store", lambda: store)
    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    app = FastAPI()
    app.include_router(http.router)
    test_client = TestClient(app)
    test_client.headers.update({"x-internal-secret": SECRET, "x-user-id": "amin"})
    test_client.store = store
    return test_client


def _create(store: CheckInStore, fingerprint: str = "sentry:42", project_id: str = "pizza") -> dict:
    return store.create(project_id, fingerprint, title="TypeError", kind="reactive", source="sentry",
                        severity="high", evidence={"issue_id": fingerprint.split(":")[1]}, actor="sentry")


def test_routes_need_the_internal_secret(client):
    assert client.get("/checkins", headers={"x-internal-secret": "wrong"}).status_code == 401


def test_list_and_detail(client):
    first = _create(client.store)
    _create(client.store, "sentry:7", project_id="other")
    listed = client.get("/checkins", params={"project_id": "pizza"}).json()["check_ins"]
    assert [c["id"] for c in listed] == [first["id"]]
    assert client.get("/checkins", params={"project_id": "../etc"}).status_code == 400
    detail = client.get(f"/checkins/{first['id']}").json()
    assert detail["check_in"]["fingerprint"] == "sentry:42"
    assert [a["action"] for a in detail["activity"]] == ["created"]
    assert client.get("/checkins/ci_missing").status_code == 404


def test_done_moves_to_verification_and_records_the_user(client):
    check_in = _create(client.store)
    moved = client.post(f"/checkins/{check_in['id']}/transition", json={"status": "awaiting_verification"})
    assert moved.status_code == 200 and moved.json()["check_in"]["status"] == "awaiting_verification"
    assert client.store.activity(check_in["id"])[-1]["actor"] == "amin"
    # Only verification resolves; the API never does.
    refused = client.post(f"/checkins/{check_in['id']}/transition", json={"status": "resolved"})
    assert refused.status_code == 422  # not a status a caller can request


def test_dismiss_requires_reason(client):
    check_in = _create(client.store)
    missing = client.post(f"/checkins/{check_in['id']}/transition", json={"status": "dismissed"})
    assert missing.status_code == 400 and "reason" in missing.json()["detail"]
    dismissed = client.post(f"/checkins/{check_in['id']}/transition",
                            json={"status": "dismissed", "reason": "noise", "note": "flaky upstream"})
    assert dismissed.json()["check_in"]["dismiss_reason"] == "noise"
    again = client.post(f"/checkins/{check_in['id']}/transition", json={"status": "in_progress"})
    assert again.status_code == 409


def test_snooze_needs_a_future_date(client):
    check_in = _create(client.store)
    assert client.post(f"/checkins/{check_in['id']}/transition", json={"status": "snoozed"}).status_code == 400
    future = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    snoozed = client.post(f"/checkins/{check_in['id']}/transition",
                          json={"status": "snoozed", "snooze_until": future})
    assert snoozed.json()["check_in"]["snooze_until"] == future


def test_transitions_need_a_user(client):
    check_in = _create(client.store)
    response = client.post(f"/checkins/{check_in['id']}/transition", json={"status": "in_progress"},
                           headers={"x-user-id": ""})
    assert response.status_code == 400


def test_project_default_owner(client):
    assert client.get("/checkins/projects/pizza/owner").json() == {"owner_sub": None}
    assert client.put("/checkins/projects/pizza/owner", json={"owner_sub": "sara"}).json() == {"owner_sub": "sara"}
    assert client.store.default_owner("pizza") == "sara"
    assert client.put("/checkins/projects/pizza/owner", json={"owner_sub": None}).json() == {"owner_sub": None}


def test_main_app_serves_the_routes():
    from main import app

    paths = {route.path for route in app.routes}
    assert {"/checkins", "/checkins/{check_in_id}", "/checkins/{check_in_id}/transition"} <= paths


# ---- AI root cause (.archcore/check-in-calendar/check-in-root-cause.spec.md; plan T14) -------------------------------

ISSUE_ROW = {"issue_id": "42", "exception_type": "TypeError", "normalized_message": "Cannot read <str>", "count": 17,
             "first_seen": None, "last_seen": None, "release": None, "environment": None, "revision_id": None,
             "symbol_id": None, "frames": [{"path": "app/a.php", "function": "f", "line": 3, "symbol_id": None}]}
ANSWER = '{"root_cause": "Null gateway result.", "confidence": "high", "suggested_fix": "Check it.", "evidence_refs": ["issue"]}'


@pytest.fixture()
def analysis(client, monkeypatch):
    """Consent given, a remote model configured, the issue stored; the model is a recorder."""
    import infra.remote_consent as consent
    import runtime.llm as llm

    state = {"consent": True, "configured": True, "answer": ANSWER, "calls": 0}

    def require(project_id):
        if not state["consent"]:
            raise consent.RemoteSourceNotAllowed(consent.NOT_ALLOWED_REASON)

    def model_call(prompt, **kwargs):
        state["calls"] += 1
        if isinstance(state["answer"], Exception):
            raise state["answer"]
        return state["answer"], "gpt-6.1-terra", "remote"

    monkeypatch.setattr(consent, "require_remote_source_allowed", require)
    monkeypatch.setattr(llm, "remote_configured", lambda: state["configured"])
    monkeypatch.setattr(http, "_issue", lambda project_id, issue_id: ISSUE_ROW if issue_id == "42" else None)
    monkeypatch.setattr(http, "_analysis_deps", lambda: {"registry": None, "definitions_loader": None,
                                                          "archive_loader": None, "model_call": model_call})
    return state


def test_analysis_needs_remote_consent(client, analysis):
    check_in = _create(client.store)
    analysis["consent"] = False
    refused = client.post(f"/checkins/{check_in['id']}/analysis")
    assert refused.status_code == 409 and analysis["calls"] == 0
    analysis["consent"] = True
    analysis["configured"] = False
    assert client.post(f"/checkins/{check_in['id']}/analysis").status_code == 503 and analysis["calls"] == 0
    analysis["configured"] = True
    done = client.post(f"/checkins/{check_in['id']}/analysis")
    assert done.status_code == 200
    body = done.json()["analysis"]
    assert (body["label"], body["root_cause"], body["confidence"], body["model"]) == (
        "hypothesis", "Null gateway result.", "high", "gpt-6.1-terra")
    assert client.get(f"/checkins/{check_in['id']}/analysis").json()["analysis"]["root_cause"] == "Null gateway result."
    analyzed = [a for a in client.store.activity(check_in["id"]) if a["action"] == "analyzed"]
    assert [a["actor"] for a in analyzed] == ["amin"], "root-cause spec 11: one analyzed entry naming the user"


def test_analysis_failures_keep_the_previous_one(client, analysis):
    check_in = _create(client.store)
    client.post(f"/checkins/{check_in['id']}/analysis")
    for answer in ('{"root_cause": ""}', RuntimeError("upstream 500 with prompt text")):
        analysis["answer"] = answer
        failed = client.post(f"/checkins/{check_in['id']}/analysis")
        assert failed.status_code == 502
        assert "prompt text" not in failed.text
    assert client.get(f"/checkins/{check_in['id']}/analysis").json()["analysis"]["root_cause"] == "Null gateway result."


def test_analysis_only_for_stored_sentry_issues(client, analysis):
    other = client.store.create("pizza", "manual:1", title="Review deps", kind="recurring", source="manual",
                                severity="low", evidence={}, actor="amin")
    assert client.post(f"/checkins/{other['id']}/analysis").status_code == 400
    gone = _create(client.store, "sentry:99")
    assert client.post(f"/checkins/{gone['id']}/analysis").status_code == 404
    assert client.post("/checkins/ci_missing/analysis").status_code == 404
    assert analysis["calls"] == 0
    assert client.get(f"/checkins/{gone['id']}/analysis").json() == {"analysis": None}


def test_rating_an_analysis(client, analysis):
    check_in = _create(client.store)
    url = f"/checkins/{check_in['id']}/analysis/rating"
    assert client.put(url, json={"rating": "helpful"}).status_code == 404
    client.post(f"/checkins/{check_in['id']}/analysis")
    assert client.put(url, json={"rating": "meh"}).status_code == 422
    rated = client.put(url, json={"rating": "helpful"}).json()["analysis"]
    assert (rated["rating"], rated["rated_by"]) == ("helpful", "amin")
    assert client.put(url, json={"rating": "helpful"}, headers={"x-user-id": ""}).status_code == 400


# ---- rules, dry runs and the owner map (.archcore/check-in-calendar/check-in-rules.spec.md; plan T22) ----------------

def _recent(days_ago: float, **fields):
    from datetime import datetime, timedelta, timezone

    seen = (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {**ISSUE_ROW, "last_seen": seen, "environment": "production", "substatus": None, **fields}


RULE = "id: prod\nname: Production\nwhen: {event: new_issue, environments: [production], min_events: 10}\n"


def test_rules_are_listed_saved_and_versioned(client):
    listed = client.get("/checkins/projects/pizza/rules").json()["rules"]
    assert [r["id"] for r in listed] == ["new-sentry-issue", "sentry-issue-regression", "route-p95-regression"]
    assert listed[0]["is_default"] is True and "event: new_issue" in listed[0]["yaml"]
    saved = client.put("/checkins/projects/pizza/rules", json={"rules": [RULE]})
    assert saved.status_code == 200 and [r["id"] for r in saved.json()["rules"]] == ["prod"]
    client.put("/checkins/projects/pizza/rules", json={"rules": [RULE.replace("10", "20")]})
    versions = client.get("/checkins/projects/pizza/rules/prod/versions").json()["versions"]
    assert [(v["version"], v["saved_by"]) for v in versions] == [(2, "amin"), (1, "amin")]
    bad = client.put("/checkins/projects/pizza/rules", json={"rules": [RULE.replace("new_issue", "deploys")]})
    assert bad.status_code == 400 and "deploys" in bad.json()["detail"]
    assert client.put("/checkins/projects/pizza/rules", json={"rules": [RULE]}, headers={"x-user-id": ""}).status_code == 400
    assert client.get("/checkins/projects/../rules").status_code in (400, 404)


def test_dry_run_lists_matches_and_creates_nothing(client, monkeypatch):
    issues = [_recent(1, issue_id="1", count=50), _recent(2, issue_id="2", count=3), _recent(9, issue_id="3", count=99),
              _recent(1, issue_id="4", count=50, environment="staging"), _recent(1, issue_id="5", count=12)]
    monkeypatch.setattr(http, "_recent_issues", lambda project_id: issues)
    _create(client.store, "sentry:5")
    disabled = RULE + "enabled: false\n"
    result = client.post("/checkins/projects/pizza/rules/dry-run", json={"rule": disabled}).json()
    assert [m["issue_id"] for m in result["matches"]] == ["1"]  # 5 already has a check-in; 3 is older than 7 days
    assert result["checked"] == 4 and result["rule"]["id"] == "prod"
    regression = "id: back\nname: Back\nwhen: {event: issue_regression}\n"
    issues.append(_recent(1, issue_id="6", substatus="regressed"))
    assert [m["issue_id"] for m in client.post("/checkins/projects/pizza/rules/dry-run",
                                               json={"rule": regression}).json()["matches"]] == ["6"]
    assert client.post("/checkins/projects/pizza/rules/dry-run", json={"rule": "id: x"}).status_code == 400
    assert [c["fingerprint"] for c in client.store.list(project_id="pizza")] == ["sentry:5"]


def test_owner_map_round_trip(client):
    assert client.get("/checkins/projects/pizza/owner-map").json() == {"owner_map": {}}
    saved = client.put("/checkins/projects/pizza/owner-map", json={"owner_map": {"@Payments": "sub-pay"}})
    assert saved.json() == {"owner_map": {"@payments": "sub-pay"}}
    bad = client.put("/checkins/projects/pizza/owner-map", json={"owner_map": {"two words": "x"}})
    assert bad.status_code == 400


def test_dry_run_of_a_route_rule_lists_slower_routes(client, monkeypatch):
    comparison = {"current_revision": "rev_new", "baseline_revision": "rev_old", "current_revision_created_at": None,
                  "routes": [{"route_id": "route:GET /orders", "method": "GET", "route": "/orders", "increase_pct": 30.0,
                              "current_p95_ms": 260.0, "baseline_p95_ms": 200.0, "current_requests": 50,
                              "baseline_requests": 50},
                             {"route_id": "route:GET /health", "method": "GET", "route": "/health", "increase_pct": 4.0,
                              "current_p95_ms": 5.2, "baseline_p95_ms": 5.0, "current_requests": 900,
                              "baseline_requests": 900}]}
    monkeypatch.setattr(http, "_route_comparison", lambda project_id: comparison)
    rule = "id: slow\nname: Slow\nwhen: {event: route_p95_regression, min_increase_pct: 15}\n"
    result = client.post("/checkins/projects/pizza/rules/dry-run", json={"rule": rule}).json()
    assert [(m["route_id"], m["action"]) for m in result["matches"]] == [("route:GET /orders", "create")]
    assert (result["current_revision"], result["baseline_revision"]) == ("rev_new", "rev_old")
    assert client.store.list(project_id="pizza") == []


def test_dry_runs_of_source_event_rules_and_unreadable_latency(client, monkeypatch):
    """Rules spec 22 and F6, recorded at closeout."""
    monkeypatch.setattr(http, "_recent_issues", lambda project_id: [_recent(1)])
    rule = "id: ci\nname: CI\nwhen: {event: ci_failed}\n"
    result = client.post("/checkins/projects/pizza/rules/dry-run", json={"rule": rule})
    assert result.status_code == 200 and result.json()["matches"] == []

    def unreadable(project_id):
        raise RuntimeError("ClickHouse is down")

    monkeypatch.setattr(http, "_route_comparison", unreadable)
    route_rule = "id: slow\nname: Slow\nwhen: {event: route_p95_regression}\n"
    assert client.post("/checkins/projects/pizza/rules/dry-run", json={"rule": route_rule}).status_code == 503
    assert client.store.list(project_id="pizza") == []


GOOD_DRAFT = "```yaml\nid: slow-routes\nname: Slow routes\nenabled: true\nwhen:\n  event: route_p95_regression\n  min_increase_pct: 20\nthen:\n  severity: medium\n```"


@pytest.fixture()
def drafting(client, monkeypatch):
    """Consent given, a remote model configured; the model answers from a queue and records its prompts."""
    import infra.remote_consent as consent
    import runtime.llm as llm

    state = {"answers": [GOOD_DRAFT], "prompts": []}

    def model_call(prompt, **kwargs):
        state["prompts"].append(prompt)
        return state["answers"].pop(0), "gpt-6.1-terra", "remote"

    monkeypatch.setattr(consent, "require_remote_source_allowed", lambda project_id: None)
    monkeypatch.setattr(llm, "remote_configured", lambda: True)
    monkeypatch.setattr(http, "_draft_model_call", lambda: model_call)
    return state


def test_rule_draft_returns_valid_yaml_without_saving(client, drafting):
    done = client.post("/checkins/projects/pizza/rules/draft", json={"description": "Warn when a route gets 20% slower"})
    assert done.status_code == 200
    assert done.json()["yaml"].startswith("id: slow-routes") and "```" not in done.json()["yaml"]
    assert "Warn when a route gets 20% slower" in drafting["prompts"][0]
    assert all(rule["id"] != "slow-routes" for rule in client.get("/checkins/projects/pizza/rules").json()["rules"])


def test_rule_draft_gets_one_correction_round_then_refuses(client, drafting):
    drafting["answers"] = ["id: x\nwhen:\n  event: nope\n", GOOD_DRAFT]
    assert client.post("/checkins/projects/pizza/rules/draft", json={"description": "slow"}).status_code == 200
    assert "name must be text" in drafting["prompts"][1]
    drafting["answers"] = ["id: x", "id: y"]
    refused = client.post("/checkins/projects/pizza/rules/draft", json={"description": "slow"})
    assert refused.status_code == 502 and "valid rule" in refused.json()["detail"]


def test_rule_draft_avoids_an_id_already_in_use(client, drafting):
    drafting["answers"] = [GOOD_DRAFT.replace("slow-routes", "new-sentry-issue")]
    done = client.post("/checkins/projects/pizza/rules/draft", json={"description": "slow"})
    assert done.json()["yaml"].startswith("id: new-sentry-issue-2")


# ---- Sentry backlog (.archcore/check-in-calendar/check-in-rules.spec.md 23-26) --------------------------------------

def test_the_backlog_is_previewed_and_moved_only_as_confirmed(client):
    for n in range(3):
        client.store.create("pizza", f"sentry:{n}", title=f"Old error {n}", kind="reactive", source="sentry",
                            severity="low", evidence={"first_seen": "2026-11-01T00:00:00Z"}, actor="sentry")
    assert client.get("/checkins/projects/pizza/backlog").json()["count"] == 0  # no first sync recorded yet
    client.store.start_backlog("pizza", "2026-12-01T00:00:00+00:00")
    preview = client.get("/checkins/projects/pizza/backlog").json()
    assert preview["count"] == 3 and [row["title"] for row in preview["sample"]] == ["Old error 0", "Old error 1",
                                                                                      "Old error 2"]
    stale = client.post("/checkins/projects/pizza/backlog/release", json={"expected": 5})
    assert stale.status_code == 409 and len(client.store.list(project_id="pizza")) == 3
    assert client.post("/checkins/projects/pizza/backlog/release", json={"expected": 3},
                       headers={"x-user-id": ""}).status_code == 400
    moved = client.post("/checkins/projects/pizza/backlog/release", json={"expected": 3}).json()
    assert moved == {"removed": 3, "count": 0} and client.store.list(project_id="pizza") == []


def test_a_dry_run_counts_backlog_issues_instead_of_listing_them(client, monkeypatch):
    now = datetime.now(timezone.utc)
    client.store.start_backlog("pizza", (now - timedelta(days=2)).isoformat())
    issues = [{"issue_id": "old", "count": 5, "first_seen": (now - timedelta(days=30)).isoformat(),
               "last_seen": now.isoformat(), "exception_type": "KeyError"},
              {"issue_id": "new", "count": 5, "first_seen": (now - timedelta(days=1)).isoformat(),
               "last_seen": now.isoformat(), "exception_type": "TypeError"}]
    monkeypatch.setattr(http, "_recent_issues", lambda project_id: issues)
    body = client.post("/checkins/projects/pizza/rules/dry-run",
                       json={"rule": "id: all\nname: All\nwhen: {event: new_issue}\n"}).json()
    assert [m["issue_id"] for m in body["matches"]] == ["new"] and body["backlog"] == 1
