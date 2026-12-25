"""AI review of code changes in the background: recorded at once, finished later, sent to clients that expect it.

Spec: @.archcore/api-alerts-and-requests/api-change-alert-delivery.spec.md (clauses 18-22, 26-29, F3).
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from api_contracts import ai_drift
from api_contracts import events as change_events
from api_contracts import service as service_module
from api_contracts.service import ContractService
from api_contracts.store import ContractStore
from tests.test_contract_change_events import OLD_ROUTES, contract, routes, upload
from tests.test_contract_early_read import backend  # noqa: F401 — a fixture

RUNNING = "AI review is running."


class Registry:
    """A back end with commits r1, r2, ...; the newest first, as the real registry lists them."""

    def __init__(self) -> None:
        self.rows: list[dict] = []

    def add(self, revision_id: str, branch: str = "main") -> dict:
        row = {"project_id": "backend", "revision_id": revision_id, "state": "ready", "source_kind": "git", "commit": {"branch": branch}}
        self.rows.insert(0, row)
        return row

    def project_revisions(self, _project_id):
        return self.rows

    def get_by_revision_id(self, _project_id, revision_id):
        return next((row for row in self.rows if row["revision_id"] == revision_id), None)


class Model:
    """The AI model: it answers when the test lets it, with the verdict the test chose."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.answers = threading.Semaphore(0)
        self.verdict: dict | Exception = {"affects": "response", "severity": "breaking", "explanation": "id is gone."}

    def __call__(self, _project_id: str, prompt: dict) -> dict:
        self.asked.append(prompt["changes"][0]["diff"])
        assert self.answers.acquire(timeout=20)
        if isinstance(self.verdict, Exception):
            raise self.verdict
        return {"operations": [{"operation": row["operation"], **self.verdict} for row in prompt["operations"]]}


class Scene:
    def __init__(self, root: Path, monkeypatch) -> None:
        self.root, self.model, self.registry = root, Model(), Registry()
        self.pushed: list[tuple[dict, bool]] = []
        self.documents: dict[str, dict] = {}
        self.service = self.started()
        monkeypatch.setattr(change_events, "publish_change", self._publish)
        monkeypatch.setattr("projects.backend_routes.routes_for_revision", lambda _project, revision: self.documents[revision])
        monkeypatch.setattr("inspection.impact_service.run_impact", lambda *_a, **_k: {
            "changed": [], "routes": [{"method": "GET", "path": "/pets", "fqn": "PetController::index", "depth": 1}]})
        monkeypatch.setattr(service_module, "why_not_reviewable", lambda _project: None)
        self.source = self.service.store.create_source("backend", "upload", "Pets", {})
        upload(self.service, self.source["source_id"], contract())
        self.service.store.attach(self.source["source_id"], "backend", "provider")
        self.service.store.attach(self.source["source_id"], "web", "consumer")
        self.commit("r1", detect=False)

    def started(self) -> ContractService:
        """The service as it is after a start; a restart is a second one on the same database."""
        service = ContractService(ContractStore(self.root / "contracts"), registry=self.registry)
        service.reviews.reviewer = self.model
        return service

    def _publish(self, event, projects, _roles=None, *, updates_only=False):
        assert set(projects) == {"web", "backend"}
        self.pushed.append((event, updates_only))

    def commit(self, revision_id: str, *, without: str | None = None, branch: str = "main", detect: bool = True) -> dict | None:
        """A commit that edits a file behind ``GET /pets`` and may remove a route. Returns the event it made."""
        folder = self.root / revision_id
        folder.mkdir()
        (folder / "Pet.php").write_text(f"<?php // {revision_id}\n")
        kept = [(row["method"], row["path"], row["action"]) for row in OLD_ROUTES["routes"] if row["method"] != without]
        self.documents[revision_id] = {**routes(*kept), "root": str(folder)}
        revision = self.registry.add(revision_id, branch)
        return self.service.detect_code_drift("backend", revision)[0] if detect else None

    def listed(self, **options) -> list[dict]:
        return self.service.events_for_project("web", "dev", **options)["events"]

    def ended(self, event: dict) -> dict:
        """The event once its review ended and clients were told, which is the last step."""
        for _ in range(2000):
            if any(row["event_id"] == event["event_id"] and row["review"] != "pending" for row, _ in self.pushed):
                return self.service.store.get_event(event["event_id"])
            time.sleep(0.005)
        raise AssertionError("the review did not end")

    def answer(self, event: dict) -> dict:
        self.model.answers.release()
        return self.ended(event)


@pytest.fixture
def scene(tmp_path, monkeypatch):
    made = Scene(tmp_path, monkeypatch)
    yield made
    for _ in range(20):
        made.model.answers.release()
    made.service.reviews.stop()


def test_a_change_is_recorded_before_the_model_answers_and_replaced_when_it_does(scene):
    event = scene.commit("r2")                                                 # returns while the model still thinks
    assert (event["review"], event["max_severity"]) == ("pending", "risky")
    assert [(item["code"], item["operation"]) for item in event["items"]] == [("code_behind_operation_changed", "GET /pets")]
    assert event["items"][0]["message"].endswith(RUNNING)
    assert scene.listed() == []                                               # a client that does not expect updates
    assert [row["review"] for row in scene.listed(updates=True)] == ["pending"]

    done = scene.answer(event)
    assert (done["review"], done["event_id"], done["created_at"]) == ("done", event["event_id"], event["created_at"])
    assert [(item["code"], item["severity"]) for item in done["items"]] == [("ai_inferred_change", "risky")]
    assert done["seq"] > event["seq"] and done["summary"] == {"breaking": 0, "risky": 1, "safe": 0}
    for updates in (False, True):
        assert [row["event_id"] for row in scene.listed(after_seq=event["seq"], updates=updates)] == [event["event_id"]]
    assert [(row["review"], updates_only) for row, updates_only in scene.pushed] == [("pending", True), ("done", False)]


def test_a_breaking_change_does_not_wait_for_the_review(scene):
    event = scene.commit("r2", without="DELETE")
    assert (event["review"], event["max_severity"]) == ("pending", "breaking")
    assert [row["review"] for row in scene.listed()] == ["pending"]
    done = scene.answer(event)
    assert {item["code"] for item in done["items"]} == {"route_removed_in_code", "ai_inferred_change"}
    assert [updates_only for _event, updates_only in scene.pushed] == [False, False]


def test_a_review_that_finds_nothing_withdraws_the_change(scene):
    event = scene.commit("r2")
    scene.model.verdict = {"affects": "none", "severity": "safe"}
    cleared = scene.answer(event)
    assert (cleared["review"], cleared["items"], cleared["max_severity"]) == ("cleared", [], None)
    assert scene.listed() == scene.listed(updates=True) == scene.listed(after_seq=event["seq"]) == []
    [row] = scene.listed(after_seq=event["seq"], updates=True)
    assert (row["event_id"], row["review"]) == (event["event_id"], "cleared")
    assert scene.pushed[-1][0]["review"] == "cleared" and scene.pushed[-1][1] is True


def test_the_new_seq_is_higher_than_any_used_before_and_never_used_again(scene):
    store = scene.service.store
    first = scene.commit("r2")
    gone = store.create_source("backend", "upload", "Other", {})
    highest = store.record_event(gone["source_id"], "backend", "contract", [], max_severity=None, summary={})["seq"]
    store.delete_source(gone["source_id"])
    done = scene.answer(first)
    assert done["seq"] == highest + 1
    assert store.record_event(scene.source["source_id"], "backend", "contract", [], max_severity=None, summary={})["seq"] == highest + 2
    assert store.finish_review(first["event_id"], [], max_severity=None, summary={}) is None      # it ends once


def test_an_effect_brings_back_a_change_that_was_marked_as_seen(scene):
    event = scene.commit("r2")
    scene.service.store.acknowledge(event["event_id"], "dev")
    assert scene.listed(updates=True)[0]["acknowledged"] is True
    scene.answer(event)
    assert scene.listed()[0]["acknowledged"] is False and scene.pushed[-1][0]["acknowledged"] is False

    second = scene.commit("r3")
    scene.service.store.acknowledge(second["event_id"], "dev")
    scene.model.verdict = RuntimeError("the model is down")
    failed = scene.answer(second)                                              # nothing new was found
    assert failed["review"] == "done" and "the model is unavailable" in failed["items"][0]["message"]
    assert scene.listed()[0]["acknowledged"] is True and "acknowledged" not in scene.pushed[-1][0]


def test_reviews_run_one_at_a_time_oldest_first_while_commits_go_on(scene):
    events = [scene.commit(revision) for revision in ("r2", "r3", "r4")]
    assert len(scene.model.asked) <= 1
    for event in events:
        assert scene.answer(event)["review"] == "done"
    assert ["r2" in asked and "r3" not in asked for asked in scene.model.asked] == [True, False, False]
    assert ["+<?php // r2", "+<?php // r3", "+<?php // r4"] == [asked.splitlines()[-1] for asked in scene.model.asked]


def test_a_restart_continues_pending_reviews(scene):
    event = scene.commit("r2")
    scene.service.reviews._finish = lambda *_a: None                           # the first process stops here
    scene.service.reviews._stopped = True
    scene.model.answers.release()
    scene.service = scene.started()
    scene.service.reviews.start()
    done = scene.answer(event)
    assert done["review"] == "done" and done["items"][0]["code"] == "ai_inferred_change"


def test_a_restart_after_the_code_was_removed_ends_the_review_with_the_reason(scene):
    event = scene.service.store.record_event(
        scene.source["source_id"], "backend", "code", [{"severity": "risky", "code": "code_behind_operation_changed",
        "operation": "GET /pets", "message": f"Code changed; {RUNNING}", "review": "pending"}],
        max_severity="risky", summary={}, from_revision_id="gone", to_revision_id="r1", review="pending")
    scene.service.reviews.start()
    [item] = scene.ended(event)["items"]
    assert "code of this change is no longer available" in item["message"] and "review" not in item


def test_reviews_that_take_too_long_end_also_while_the_model_is_busy(scene):
    scene.service.reviews.limit = 1.5
    running, waiting = scene.commit("r2"), scene.commit("r3", without="DELETE")
    for event in (running, waiting):
        ended = scene.ended(event)                                             # the model never answered
        message = next(item["message"] for item in ended["items"] if item["code"] == "code_behind_operation_changed")
        assert ended["review"] == "done" and "did not end within" in message and RUNNING not in message
    late = scene.service.store.get_event(running["event_id"])
    scene.model.answers.release()                                              # an answer after the limit changes nothing
    time.sleep(0.1)
    assert scene.service.store.get_event(running["event_id"]) == late


def test_an_old_pending_event_ends_at_the_next_start(scene, monkeypatch):
    long_ago = (datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat(timespec="seconds")
    with monkeypatch.context() as patch:
        patch.setattr("api_contracts.store._now", lambda: long_ago)
        event = scene.service.store.record_event(scene.source["source_id"], "backend", "code", [{
            "severity": "risky", "code": "code_behind_operation_changed", "operation": "GET /pets",
            "message": RUNNING, "review": "pending"}], max_severity="risky", summary={}, review="pending")
    scene.service.reviews.start()
    assert "within 5 minutes" in scene.ended(event)["items"][0]["message"]
    assert scene.model.asked == []


@pytest.mark.parametrize("reason", [ai_drift.CONSENT_OFF, ai_drift.NO_MODEL])
def test_without_a_model_to_ask_the_final_change_is_recorded_at_once(scene, monkeypatch, reason):
    monkeypatch.setattr(service_module, "why_not_reviewable", lambda _project: reason)
    event = scene.commit("r2")
    assert event["review"] is None and event["items"][0]["message"].endswith(reason)
    assert [row["event_id"] for row in scene.listed()] == [event["event_id"]]
    assert [updates_only for _event, updates_only in scene.pushed] == [False]


def test_whether_a_model_can_be_asked(monkeypatch):
    from infra import remote_consent
    from infra.settings import settings
    from runtime import llm

    def refuse(project):
        raise remote_consent.RemoteSourceNotAllowed(project)

    monkeypatch.setattr(llm, "remote_configured", lambda: True)
    monkeypatch.setattr(remote_consent, "require_remote_source_allowed", refuse)
    assert ai_drift.why_not_reviewable("backend") == ai_drift.CONSENT_OFF
    monkeypatch.setattr(remote_consent, "require_remote_source_allowed", lambda _project: None)
    assert ai_drift.why_not_reviewable("backend") is None
    assert settings.ollama_llm_model
    monkeypatch.setattr(llm, "remote_configured", lambda: False)
    assert ai_drift.why_not_reviewable("backend") is None                      # the local model


def test_a_branch_change_is_announced_to_nobody_but_its_end_reaches_clients_that_show_it(scene):
    [attachment] = [row for row in scene.service.store.list_attachments(project_id="backend") if row["role"] == "provider"]
    scene.service.store.set_attachment_branch(attachment["attachment_id"], "main")
    event = scene.commit("r2", without="DELETE", branch="feature/x")
    assert (event["lane"], event["review"], scene.pushed) == ("feature/x", "pending", [])
    scene.answer(event)
    assert [updates_only for _event, updates_only in scene.pushed] == [True]


def test_the_next_index_job_runs_while_a_review_is_still_running(backend, monkeypatch, tmp_path):  # noqa: F811
    model = Model()
    backend.contracts.reviews.reviewer = model
    monkeypatch.setattr(service_module, "why_not_reviewable", lambda _project: None)
    monkeypatch.setattr("inspection.impact_service.run_impact", lambda *_a, **_k: {
        "changed": [], "routes": [{"method": "GET", "path": "/pets", "fqn": "PetController::index", "depth": 1}]})
    commits = [backend.commit(letter, contract()) for letter in "abc"]
    for sha in commits:
        folder = tmp_path / sha
        folder.mkdir()
        (folder / "Pet.php").write_text(sha)
        backend.routes[backend.revision_id(sha)] = {**OLD_ROUTES, "root": str(folder)}
        backend.index_next()                                                   # the real index worker, one job
        assert backend.registry.get("backend", sha)["state"] == "ready"
    listed = backend.contracts.events_for_project("web", updates=True)["events"]
    assert [row["review"] for row in listed] == ["pending", "pending"]         # the model has not answered yet
    model.answers.release(2)
    for row in listed:
        for _ in range(2000):
            if backend.contracts.store.get_event(row["event_id"])["review"] == "done":
                break
            time.sleep(0.005)
    assert [row["review"] for row in backend.contracts.events_for_project("web")["events"]] == ["done", "done"]
    backend.contracts.reviews.stop()


def test_streams_and_long_polls_get_updates_only_when_they_ask():
    event = {"seq": 5, "event_id": "ce_5", "kind": "code", "items": [], "review": "pending"}

    async def scenario():
        old, new = (change_events.change_events(["web"], keepalive=0.05, updates=updates) for updates in (False, True))
        await anext(old), await anext(new)
        with change_events.ChangeWaiter(["web"]) as old_poll, change_events.ChangeWaiter(["web"], updates=True) as new_poll:
            assert change_events.publish_change(event, ["web"], updates_only=True) == 2
            assert json.loads((await anext(new)).split("data: ")[1])["review"] == "pending"
            assert await anext(old) == ": keep-alive\n\n"
            assert await new_poll.wait(1) is True and await old_poll.wait(0.05) is False
            assert change_events.publish_change({**event, "seq": 6, "review": "done"}, ["web"]) == 4
            assert "ce_5" in await anext(old)
        await old.aclose(), await new.aclose()

    asyncio.run(scenario())
