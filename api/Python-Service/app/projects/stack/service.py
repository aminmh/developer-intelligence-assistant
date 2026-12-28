"""The stack of one revision's source: an operator's choice, else the stored or new decision of the model."""

from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from typing import Any, Callable

from projects.stack.decision import VERSION, InvalidDecision, check, decide
from projects.stack.evidence import Evidence, collect, folders_of, walk
from projects.stack.model import StackUnavailable, require_model
from projects.stack.readers import request_readers, route_readers
from projects.stack.store import StackStore, default_store

MIN_CONFIDENCE = 0.7
_evidence: OrderedDict[tuple, Evidence] = OrderedDict()      # of immutable archives only
_asking: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def evidence_of(source: Any) -> Evidence:
    key = (source.archive_sha256, tuple(source.exclusion_patterns))
    if source.archive_sha256 and key in _evidence:
        return _evidence[key]
    found = collect(source)
    if source.archive_sha256:
        with _guard:
            _evidence[key] = found
            while len(_evidence) > 32:
                _evidence.popitem(last=False)
    return found


def _digest(evidence: Evidence) -> str:
    """Also covers what was asked: a new reader or a changed question makes an old answer out of date."""
    return hashlib.sha256("\n".join([str(VERSION), *route_readers(), "", *request_readers(), evidence.digest]).encode()).hexdigest()


def _result(applications: list[dict[str, Any]], decided_by: str, **more: Any) -> dict[str, Any]:
    unsure = [item for item in applications if item.get("confidence", 1) < MIN_CONFIDENCE]
    return {"status": "unsure" if unsure else "decided", "decided_by": decided_by, "applications": applications, **more}


def _still_there(applications: list[dict[str, Any]], evidence: Evidence, *, cited: bool) -> bool:
    try:
        check(applications, folders=evidence.folders, files=evidence.files if cited else None, route_readers=route_readers(),
              request_readers=request_readers())
    except InvalidDecision:
        return False
    return True


def saved_stack(project_id: str, source: Any, *, store: StackStore | None = None) -> dict[str, Any] | None:
    """The operator's choice or the stored decision for this source. It asks nothing and sends nothing."""
    store = store or default_store()
    choice = store.choice(project_id)
    if not choice and not store.newest_decision(project_id):
        return None                                              # before the source is walked
    evidence = evidence_of(source)
    if choice and _still_there(choice["applications"], evidence, cited=False):
        return _result(choice["applications"], "operator", chosen_by=choice["user_id"], chosen_at=choice["created_at"])
    saved = store.decision(project_id, _digest(evidence))
    return _result(saved["applications"], "ai", model=saved["model"]) if saved else None


def stack_of(project_id: str, source: Any, *, store: StackStore | None = None, model_call: Callable[..., Any] | None = None) -> dict[str, Any]:
    """:func:`saved_stack`, else the model's decision, which is stored. When the model cannot be asked, the newest stored
    decision is used if everything it names is still there. Raises :class:`StackUnavailable` with what to do."""
    store = store or default_store()
    if saved := saved_stack(project_id, source, store=store):
        return saved
    evidence = evidence_of(source)
    digest = _digest(evidence)
    with _guard:
        lock = _asking.setdefault(f"{project_id}:{digest}", threading.Lock())
    with lock:                                                   # a second reader waits for the first one's answer
        if saved := saved_stack(project_id, source, store=store):
            return saved
        try:
            require_model(project_id, model_call)
            applications, model = decide(evidence, route_readers=route_readers(), request_readers=request_readers(), model_call=model_call)
        except StackUnavailable as exc:
            older = store.newest_decision(project_id)
            if older and _still_there(older["applications"], evidence, cited=True):
                return _result(older["applications"], "ai", model=older["model"], note=f"{exc} The last detected stack is used.")
            raise
        store.save_decision(project_id, digest, applications, model)
    return _result(applications, "ai", model=model)


def choose_stack(project_id: str, source: Any, applications: Any, *, user: str | None = None, store: StackStore | None = None) -> dict[str, Any] | None:
    """Save an operator's choice (None goes back to the detected stack). Raises :class:`InvalidDecision`."""
    store = store or default_store()
    if applications is None:
        store.choose(project_id, None)
        return saved_stack(project_id, source, store=store)
    if applications == []:
        raise InvalidDecision("Name at least one application.")
    chosen = check(applications, folders=folders_of(walk(source)), files=None, route_readers=route_readers(), request_readers=request_readers())
    store.choose(project_id, chosen, user)
    return saved_stack(project_id, source, store=store)


def application_for(stack: dict[str, Any], part: str) -> list[dict[str, Any]]:
    """The applications that play ``part`` ("frontend" or "backend"). Raises when the decision is too unsure to rely on."""
    found = [item for item in stack["applications"] if item["role"] in (part, "both")]
    if any(item.get("confidence", 1) < MIN_CONFIDENCE for item in found or stack["applications"]):
        raise StackUnavailable("DIA is not sure what this repository holds. An operator can confirm or correct it under Linked repositories.")
    return found
