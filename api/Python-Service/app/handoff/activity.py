"""Agent activity summary (@.archcore/project-handoff/agent-work-log-and-attribution.spec.md, clauses 14, 25-27, F4).

Verifications DIA already holds, read through the regression store, plus the work-log entries citing them. Wired
into the re-entry brief (``agent_activity``) and into handoff drafts (verification and work-log references, and the
details the drafting model sees). Descriptive only: never a measure of people.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from handoff import brief, notes, work_log
from handoff.store import HandoffStore
from modules.registry import ModuleOff, require_on

PASS, BLOCK, ATTENTION = "pass", "block", "attention"
MAX_VERIFICATIONS = 100
logger = logging.getLogger(__name__)


class ActivityUnavailable(RuntimeError):
    pass


def _regression_store() -> Any:
    require_on("regression")
    from regression.store import RegressionStore

    return RegressionStore()


def _read_verdict(project_id: str, verification: dict[str, Any], store: Any) -> dict[str, Any]:
    require_on("regression")
    from regression.verification import read

    view = read(project_id, verification["verification_id"], store=store)
    return {"verdict": view.get("verdict"), "tests": _tests(view.get("tests") or {})}


def _tests(tests: dict[str, Any]) -> str:
    """The spec's three values: ``passed``, ``failed`` or ``not_run``."""
    state = tests.get("state")
    if state in ("passed", "failed", "not_run"):
        return state
    results = tests.get("results") or {}
    if isinstance(results, dict) and (results.get("failed") or results.get("errors")):
        return "failed"
    return "passed" if results else "not_run"


@dataclass
class ActivitySources:
    regression: Callable[[], Any] = _regression_store
    verdict: Callable[[str, dict[str, Any], Any], dict[str, Any]] = _read_verdict
    handoffs: Callable[[], HandoffStore] = field(default=HandoffStore)


def summary(project_id: str, since: str | None, until: str | None = None, *, author: str | None = None,
            sources: ActivitySources | None = None) -> dict[str, Any]:
    """Clauses 25-27: verifications created in the range, with verdict, tests and ``possibly_unfinished``."""
    sources = sources or ActivitySources()
    try:
        store = sources.regression()
        rows = store.list_verifications(project_id, since=since, until=until, created_by=author, limit=MAX_VERIFICATIONS)
    except ModuleOff as exc:
        return {"status": "unavailable", "reason": str(exc), "verifications": []}
    except Exception as exc:  # noqa: BLE001 — F4
        logger.warning("handoff_activity_unavailable project=%s error_type=%s", project_id, type(exc).__name__)
        return {"status": "unavailable", "reason": "regression_store_unavailable", "verifications": []}
    verdicts: dict[str, dict[str, Any]] = {}

    def verdict_of(row: dict[str, Any]) -> dict[str, Any]:
        if row["verification_id"] not in verdicts:
            try:
                verdicts[row["verification_id"]] = sources.verdict(project_id, row, store)
            except Exception:  # noqa: BLE001 — one unreadable verification is reported, not hidden
                verdicts[row["verification_id"]] = {"verdict": "unknown", "tests": "not_run"}
        return verdicts[row["verification_id"]]

    citing = _citing_entries(project_id, sources)
    items = []
    for row in rows:
        current = verdict_of(row)
        unfinished = False
        if current["verdict"] in (BLOCK, ATTENTION):
            later = store.list_verifications(project_id, since=row["created_at"], created_by=row.get("created_by"),
                                             limit=MAX_VERIFICATIONS) if row.get("created_by") else []
            unfinished = not any(verdict_of(other)["verdict"] == PASS for other in later
                                 if other["verification_id"] != row["verification_id"])
        items.append({"verification_id": row["verification_id"], "created_by": row.get("created_by"),
                      "created_at": row["created_at"], "intent_summary": (row.get("intent") or {}).get("summary"),
                      "verdict": current["verdict"], "tests": current["tests"], "possibly_unfinished": unfinished,
                      "work_log_ids": citing.get(row["verification_id"], []),
                      "source": {"kind": "verification", "id": row["verification_id"]}})
    return {"status": "complete", "verifications": items}


def _citing_entries(project_id: str, sources: ActivitySources) -> dict[str, list[str]]:
    """Clause 14: the work-log entries that cite each verification."""
    try:
        entries = work_log.entries(sources.handoffs(), project_id, limit=200)
    except Exception:  # noqa: BLE001 — the summary stands without them
        return {}
    citing: dict[str, list[str]] = {}
    for entry in entries:
        for verification_id in entry["verification_ids"]:
            citing.setdefault(verification_id, []).append(entry["entry_id"])
    return citing


def current_verdicts(project_id: str, verification_ids: list[str], *, sources: ActivitySources | None = None) -> dict[str, dict[str, Any]]:
    """Clause 14: each cited verification's current verdict and test status; unreadable ones say ``unknown``."""
    sources = sources or ActivitySources()
    try:
        store = sources.regression()
    except Exception as exc:  # noqa: BLE001
        off = {"reason": str(exc)} if isinstance(exc, ModuleOff) else {}
        return {vid: {"verdict": "unknown", "tests": "not_run", **off} for vid in verification_ids}
    result = {}
    for verification_id in dict.fromkeys(verification_ids):
        try:
            row = store.get_verification(project_id, verification_id)
            result[verification_id] = sources.verdict(project_id, row, store)
        except Exception:  # noqa: BLE001
            result[verification_id] = {"verdict": "unknown", "tests": "not_run"}
    return result


def with_verdicts(project_id: str, entries: list[dict[str, Any]], **kwargs: Any) -> list[dict[str, Any]]:
    verdicts = current_verdicts(project_id, [vid for entry in entries for vid in entry["verification_ids"]], **kwargs)
    return [{**entry, "verifications": [{"verification_id": vid, **verdicts[vid]} for vid in entry["verification_ids"]]}
            for entry in entries]


# --- wiring ------------------------------------------------------------------------------------------------------


def brief_section(project_id: str, since: str, member: str) -> list[dict[str, Any]]:
    """The brief's ``agent_activity``; F4: an unavailable summary marks only this section unavailable."""
    require_on("regression")
    result = summary(project_id, since or None)
    if result["status"] != "complete":
        raise ActivityUnavailable(result["reason"])
    return result["verifications"]


def draft_refs(project_id: str, author: str, assignment: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Handoff clause 11: the author's verifications in the assignment window and their unexpired work-log entries."""
    since = (assignment or {}).get("started_at")
    until = (assignment or {}).get("ended_at")
    refs = [{"kind": "verification", "id": item["verification_id"], "title": item["intent_summary"] or item["verification_id"]}
            for item in summary(project_id, since, until, author=author)["verifications"]]
    refs += [{"kind": "work_log", "id": entry["entry_id"], "title": entry["goal"] or entry["entry_id"]}
             for entry in work_log.entries(HandoffStore(), project_id, author=author, since=since, limit=50)]
    return refs


def draft_details(project_id: str, refs: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    """What the drafting model sees for each reference (clause 12): summaries, verdicts and work-log fields."""
    details: dict[tuple[str, str], dict[str, Any]] = {}
    wanted = {ref["id"] for ref in refs if ref["kind"] == "verification"}
    if wanted:
        for item in summary(project_id, None)["verifications"]:
            if item["verification_id"] in wanted:
                details[("verification", item["verification_id"])] = {
                    "summary": item["intent_summary"], "verdict": item["verdict"], "tests": item["tests"],
                    "possibly_unfinished": item["possibly_unfinished"]}
    store = HandoffStore()
    for ref in refs:
        if ref["kind"] == "work_log":
            try:
                entry = work_log.get(store, project_id, ref["id"])
            except KeyError:
                continue
            if not entry["deleted"]:
                details[("work_log", ref["id"])] = {key: entry[key] for key in ("goal", "done", "decisions", "dropped",
                                                                                 "open", "verification_ids", "commits")}
    return details


def register() -> None:
    brief.add_change_section("agent_activity", brief_section)
    notes.add_reference_provider(draft_refs)
    notes.add_detail_provider(draft_details)

