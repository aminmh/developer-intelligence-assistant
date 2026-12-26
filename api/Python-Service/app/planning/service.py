"""Making a recommendation and showing it with the decisions taken on it (.archcore/planning/planning.spec.md)."""
from __future__ import annotations

from datetime import date, datetime, timezone
import json
import logging
from typing import Any, Callable

from planning import candidates
from planning.recommendation import ModelAnswerError, ModelCall, explain, with_descriptions
from planning.store import Conflict, PlanningStore, now_iso
from runtime.remote_answer import failure_message

logger = logging.getLogger(__name__)
CONSENT_OFF = "This project does not send planning data to the external model, so there are no written reasons."
NO_MODEL = "No external model is set in Settings, so there are no written reasons."


class NothingToRank(ValueError):
    """There is no candidate; the message says what to add."""


def today() -> date:
    return datetime.now(timezone.utc).date()


def model_blocked(store: PlanningStore, project_id: str) -> str | None:
    """Why nothing goes to the external model, or None. Checked right before each call (clause 12)."""
    from runtime import llm

    if not store.model_consent(project_id):
        return CONSENT_OFF
    return None if llm.remote_configured() else NO_MODEL


def recommend(store: PlanningStore, project_id: str, *, actor: str, model_call: ModelCall | None = None, on: date | None = None,
              evidence: Callable[[str], dict[str, Any]] = candidates.collect_evidence) -> str:
    """Rank, ask for reasons where that is allowed, and store both. The ranking is kept when the model fails (F4)."""
    ranking = candidates.build(store, project_id, today=on or today(), evidence=evidence)
    if not ranking["rows"]:
        raise NothingToRank("There is nothing to rank yet. Import a roadmap or add a request.")
    narrative, proposals, model = None, [], None
    note = model_blocked(store, project_id)
    if note is None:
        try:
            narrative, proposals, model = explain(with_descriptions(ranking, lambda keys: _descriptions(store, project_id, keys)), candidates.prompt_inputs(store, project_id), model_call)
        except ModelAnswerError as exc:
            note = f"{exc} The ranking is complete without its reasons."
        except Exception as exc:  # noqa: BLE001 — the model's error text may echo the prompt; keep the type only
            logger.warning("planning_model_failed project=%s error_type=%s", project_id, type(exc).__name__)
            note = f"{failure_message(exc)} The ranking is complete without its reasons."
    return store.save_recommendation(project_id, ranking, narrative=narrative, model=model, model_note=note,
                                     suggestions=proposals, created_by=actor)


def _descriptions(store: PlanningStore, project_id: str, keys: list[str]) -> dict[str, str]:
    """Issue texts for one prompt; without them the reasons are only shorter. A security level set since the sync counts."""
    from infra.public_https import RemoteError
    from planning.jira.connection import client_for

    try:
        rows = client_for(store, project_id).search(f"key in ({', '.join(keys)})", ("description", "security"), history=False)
        return {row["key"]: str(row["fields"].get("description") or "")[:1_000] for row in rows if not row["fields"].get("security")}
    except RemoteError as exc:
        logger.info("planning_descriptions_unavailable project=%s code=%s", project_id, exc.code)
        return {}


def view(store: PlanningStore, project_id: str) -> dict[str, Any] | None:
    """The newest recommendation in the order people gave it, with each row's decision."""
    found = store.recommendation(project_id)
    if found is None:
        return None
    ranking, narrative = found.pop("ranking"), found.pop("narrative") or {"summary": "", "items": {}}
    decisions = store.decisions(project_id)
    states: dict[str, dict[str, Any]] = {}
    for row in decisions:
        if row["action"] != "move":
            states.setdefault(row["candidate_id"], row)
    rows = ordered(ranking["rows"], decisions, found["recommendation_id"])
    computed = {row["id"]: position for position, row in enumerate(ranking["rows"], start=1)}
    for row in rows:
        state = states.get(row["id"])
        row["computed_position"] = computed[row["id"]]
        row["decision"] = ({key: state[key] for key in ("action", "reason", "actor", "at")}
                           if state and state["action"] != "reopen" else None)
        row["note"] = narrative["items"].get(row["id"])
    titles = {row["id"]: row["title"] for row in ranking["rows"]}
    goals = {row["goal_id"]: row["title"] for row in store.rows("planning_goals", project_id)}
    suggestions = [row | {"title": titles[row["candidate_id"]],
                          "target_title": (goals if row["kind"] == "goal" else titles)[row["target_id"]]}
                   for row in store.rows("planning_suggestions", project_id) if row["status"] == "suggested"
                   and row["candidate_id"] in titles and row["target_id"] in (goals if row["kind"] == "goal" else titles)]
    changed = candidates.inputs_hash(candidates.local_inputs(store, project_id)) != found["inputs_hash"]
    return found | {key: value for key, value in ranking.items() if key != "rows"} | {
        "rows": rows, "summary": narrative["summary"], "suggestions": suggestions, "inputs_changed": changed,
        "rejected_rows": [{"id": identity, "title": row["title"], "reason": row["reason"], "actor": row["actor"], "at": row["at"]}
                          for identity, row in states.items() if row["action"] == "reject"]}


def ordered(rows: list[dict[str, Any]], decisions: list[dict[str, Any]], recommendation_id: str) -> list[dict[str, Any]]:
    """The computed order with the moves made on this recommendation, oldest first."""
    rows = [dict(row) for row in rows]
    for move in reversed([row for row in decisions if row["action"] == "move" and row["recommendation_id"] == recommendation_id]):
        moved = next((row for row in rows if row["id"] == move["candidate_id"]), None)
        if moved is None:
            continue
        rows.remove(moved)
        moved["moved"] = True
        place = next((index for index, row in enumerate(rows) if row["id"] == move["before_id"]), len(rows))
        rows.insert(place, moved)
    return rows


def decide(store: PlanningStore, project_id: str, recommendation_id: str, candidate_id: str, action: str, *, actor: str,
           reason: str = "", before_id: str | None = None) -> None:
    """Record who decided what and why, with the row and the inputs it rested on (clause 13)."""
    found = store.recommendation(project_id, recommendation_id)
    if found is None:
        raise KeyError(recommendation_id)
    row = next((row for row in found["ranking"]["rows"] if row["id"] == candidate_id), None)
    if row is None and action == "reopen":  # rejected on an earlier list, so it is not on this one
        earlier = next((old for old in store.decisions(project_id) if old["candidate_id"] == candidate_id), None)
        row = earlier["row"] if earlier else None
    if row is None:
        raise KeyError(candidate_id)
    if action in ("move", "reject") and not reason:
        raise ValueError("Say why, so the team can follow the decision later.")
    if action == "move" and (before_id == candidate_id or before_id and all(other["id"] != before_id for other in found["ranking"]["rows"])):
        raise Conflict("The place to move it to is not on this list. Reload the page and try again.")
    store.add_decision({"project_id": project_id, "recommendation_id": recommendation_id, "candidate_id": candidate_id,
                        "title": row["title"], "action": action, "before_id": before_id if action == "move" else None,
                        "reason": reason, "actor": actor, "at": now_iso(), "inputs_hash": found["inputs_hash"],
                        "row_json": json.dumps({key: row.get(key) for key in ("title", "source", "origin", "score", "parts", "goals", "due_on",
                                                                              "size", "priority", "jira_key", "waits", "fit")})})
