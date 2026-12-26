"""Project context for newcomers (@.archcore/project-handoff/project-handoff-and-re-entry.spec.md, clauses 45-48;
@.archcore/project-handoff/re-entry-briefs-are-computed-and-agents-narrate-them.adr.md).

Assembled on request from DIA's existing stores and kept only in a 10-minute cache per revision. Each section
answers on its own: a source that fails is reported ``unavailable`` with a reason, never guessed. Every item
carries the id or link of its source.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable

from modules.registry import ModuleOff, require_on

CACHE_SECONDS = 600
BUSIEST_ROUTES, ROUTE_DAYS = 10, 14
MAX_ITEMS = 50
logger = logging.getLogger(__name__)

Section = Callable[[str, dict[str, Any] | None], list[dict[str, Any]]]


class Unavailable(RuntimeError):
    """A section's source is not set up for this project; the message is the reason shown."""


# --- sources ----------------------------------------------------------------------------------------------------


def _profile(project_id: str, head: dict[str, Any] | None) -> list[dict[str, Any]]:
    from analysis.analysis_store import AnalysisStore
    from projects.project_knowledge import profile_summary

    collection = (head or {}).get("collection_name")
    store = AnalysisStore()
    for row in store.list(limit=200):
        if collection and row.get("collection_name") == collection:
            full = store.get(row["id"]) or {}
            profile = full.get("profile_json") or full.get("profile") or {}
            if isinstance(profile, dict) and profile:
                return [{"summary": profile_summary(profile), "framework": profile.get("framework"),
                         "version": profile.get("version"), "source": {"kind": "analysis", "id": row["id"]}}]
    raise Unavailable("no_analysis_for_revision")


def _busiest_routes(project_id: str, head: dict[str, Any] | None) -> list[dict[str, Any]]:
    require_on("runtime")
    from telemetry.runtime import ClickHouseRuntime

    if not head:
        raise Unavailable("no_revision")
    summary = ClickHouseRuntime().summary(project_id, head["revision_id"], set())
    if summary.get("available") is False:
        raise Unavailable("runtime_unavailable")
    routes = sorted(summary.get("routes") or [], key=lambda row: -(row.get("requests") or row.get("count") or 0))
    return [{"route": row.get("route") or row.get("name") or row.get("route_id"), "requests": row.get("requests") or row.get("count"),
             "p95_ms": row.get("p95_ms") or row.get("p95"), "window_days": ROUTE_DAYS,
             "source": {"kind": "runtime_route", "id": str(row.get("route_id") or row.get("route"))}}
            for row in routes[:BUSIEST_ROUTES]]


def _rules(project_id: str, _head: dict[str, Any] | None) -> list[dict[str, Any]]:
    require_on("business-rules")
    from code_quality.rule_index import RuleIndex

    index = RuleIndex()
    if index.status(project_id).get("status") in (None, "never", "never_synced"):
        raise Unavailable("rules_not_synced")
    return [{"title": doc.get("title"), "url": doc.get("url"), "source": {"kind": "rule_doc", "id": doc["doc_id"]}}
            for doc in index.documents(project_id)[:MAX_ITEMS]]


def _contracts(project_id: str, _head: dict[str, Any] | None) -> list[dict[str, Any]]:
    require_on("frontend")
    from api_contracts.store import default_store

    store = default_store()
    items = [{"direction": "provided", "name": source.get("name"), "kind": source.get("kind"),
              "source": {"kind": "contract_source", "id": source["source_id"]}} for source in store.list_sources(project_id)]
    for link in store.links(project_id):
        other = link["provider_project_id"] if link["consumer_project_id"] == project_id else link["consumer_project_id"]
        direction = "used" if link["consumer_project_id"] == project_id else "used_by"
        items.append({"direction": direction, "project_id": other, "source": {"kind": "project_link", "id": other}})
    return items[:MAX_ITEMS]


def _plan_tasks(project_id: str, _head: dict[str, Any] | None) -> list[dict[str, Any]]:
    from handoff.items import Stores

    plans = Stores().ready().plans
    plan = plans.current(project_id)
    if not plan:
        raise Unavailable("no_plan")
    return [{"title": task["title"], "band": task["band"], "status": task["status"], "owner_sub": task.get("owner_sub"),
             "source": {"kind": "plan_task", "id": task["task_id"]}}
            for task in plans.tasks(plan["plan_id"])
            if task["band"] in ("P0", "P1") and task["status"] not in ("done", "dropped")][:MAX_ITEMS]


def _release_gate(project_id: str, _head: dict[str, Any] | None) -> list[dict[str, Any]]:
    require_on("release-gate")
    from release.store import default_store

    baselines = default_store().baselines(project_id)
    if not baselines:
        raise Unavailable("no_release_baseline")
    return [{"environment": row["environment"], "commit_sha": row.get("commit_sha"),
             "recorded_at": row.get("recorded_at") or row.get("created_at"),
             "link": f"/release?project={project_id}&environment={row['environment']}",
             "source": {"kind": "release_baseline", "id": row["environment"]}} for row in baselines]


def _owners(project_id: str, head: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Clause 46: CODEOWNERS, the check-in owner map and the most frequent commit authors per top folder."""
    from infra import commit_history as history
    from handoff.items import Stores

    areas: dict[str, dict[str, Any]] = {}

    def add(area: str, owner: str, source: dict[str, Any]) -> None:
        entry = areas.setdefault(area, {"area": area, "owners": [], "sources": []})
        if owner not in entry["owners"]:
            entry["owners"].append(owner)
        if source not in entry["sources"]:
            entry["sources"].append(source)

    try:
        for pattern, owner in Stores().ready().check_ins.owner_map(project_id).items():
            add(pattern, owner, {"kind": "owner_map", "id": pattern})
    except Exception:  # noqa: BLE001 — each owner source is optional
        logger.warning("handoff_context_owner_map_failed project=%s", project_id)
    if head and head.get("archive_key"):
        try:
            from inspection.codeowners import read_codeowners
            from index.storage import storage

            text = read_codeowners(storage.get_snapshot_archive(head["archive_key"])) or ""
            for line in text.splitlines():
                parts = line.split("#", 1)[0].split()
                if len(parts) >= 2:
                    for owner in parts[1:]:
                        add(parts[0], owner, {"kind": "codeowners", "id": parts[0]})
        except Exception:  # noqa: BLE001
            logger.warning("handoff_context_codeowners_failed project=%s", project_id)
    if head and head.get("commit_sha"):
        log = history.read_range(history.load_for_revision(project_id, head), head["commit_sha"], None)
        by_area: dict[str, Counter] = {}
        for commit in log["commits"]:
            for path in commit["files"]:
                area = path.split("/", 1)[0] if "/" in path else "/"
                by_area.setdefault(area, Counter())[commit["author_name"] or commit["author_email"]] += 1
        for area, authors in sorted(by_area.items(), key=lambda kv: -sum(kv[1].values()))[:20]:
            for author, _count in authors.most_common(3):
                add(area, author, {"kind": "commit_history", "id": head["commit_sha"]})
    if not areas:
        raise Unavailable("no_owner_sources")
    return list(areas.values())[:MAX_ITEMS]


SECTIONS: dict[str, Section] = {"profile": _profile, "busiest_routes": _busiest_routes, "rules": _rules,
                                "contracts": _contracts, "plan_tasks": _plan_tasks, "release_gate": _release_gate,
                                "owners": _owners}


@dataclass
class _Cache:
    entries: dict[tuple[str, str], tuple[float, dict[str, Any]]] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


_cache = _Cache()


def clear_cache() -> None:
    with _cache.lock:
        _cache.entries.clear()


def head_revision(project_id: str) -> dict[str, Any] | None:
    from telemetry.registry import default_registry

    try:
        return default_registry().latest_ready(project_id, ("upload", "git"))
    except Exception:  # noqa: BLE001 — no registry: context without a revision
        return None


def project_context(project_id: str, *, head: dict[str, Any] | None = None, sections: dict[str, Section] | None = None,
                    now: Callable[[], float] = time.monotonic) -> dict[str, Any]:
    """Clauses 45-48: each section with its status and items, cached 10 minutes per revision (never stored)."""
    head = head if head is not None else head_revision(project_id)
    key = (project_id, (head or {}).get("revision_id") or "-")
    with _cache.lock:
        hit = _cache.entries.get(key)
        if hit and hit[0] > now():
            return hit[1]
    result: dict[str, Any] = {"project_id": project_id, "revision_id": (head or {}).get("revision_id"), "sections": {}}
    for name, section in (sections or SECTIONS).items():
        try:
            result["sections"][name] = {"status": "complete", "items": section(project_id, head)}
        except (Unavailable, ModuleOff) as exc:
            result["sections"][name] = {"status": "unavailable", "reason": str(exc), "items": []}
        except Exception as exc:  # noqa: BLE001 — one failing source never hides the others
            logger.warning("handoff_context_section_failed project=%s section=%s error_type=%s",
                           project_id, name, type(exc).__name__)
            result["sections"][name] = {"status": "unavailable", "reason": "source_failed", "items": []}
    with _cache.lock:
        _cache.entries[key] = (now() + CACHE_SECONDS, result)
        for stale in [k for k, (expires, _) in _cache.entries.items() if expires <= now()]:
            _cache.entries.pop(stale, None)
    return result
