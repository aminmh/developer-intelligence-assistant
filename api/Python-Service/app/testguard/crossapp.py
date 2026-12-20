"""Front end and back end together (@.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 33-40,
Failure 6-7; @.archcore/agent-test-checks/front-end-mocks-are-checked-against-the-back-end-dia-indexes.adr.md).

- Pairing: a consumer and a provider attached to the same contract, or an operator-set ``consumes`` link, matched
  by method and path (``matched_by_path``).
- The consumer window: the consumer revisions that were newest when the provider's base and candidate revisions
  were indexed.
- Mock drift: each front-end mock's shape against the contract version the consumer attachment resolves to
  (``confirmed``), or, with no contract, against the provider's newest baseline recording (``probable``).
- Escalation of ``expectation_changed`` on a provider route by what the consumer does with it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

CONTRACT = "contract"
MATCHED_BY_PATH = "matched_by_path"


@dataclass(frozen=True)
class Partner:
    """The other side of an API for one project."""

    project_id: str                  # the other project
    role: str                        # its role: "provider" or "consumer"
    matched_by: str                  # CONTRACT or MATCHED_BY_PATH
    source_id: str | None = None     # the contract, when one pairs them
    consumer_attachment: dict[str, Any] | None = field(default=None, compare=False)  # what the consumer resolves


def partners(project_id: str, store: Any) -> list[Partner]:
    """Who sits on the other side of ``project_id``'s API: by contract first, then by operator-set link."""
    found: dict[tuple[str, str], Partner] = {}
    for mine in store.list_attachments(project_id=project_id):
        for other in store.list_attachments(source_id=mine["source_id"]):
            if other["project_id"] == project_id or other["role"] == mine["role"]:
                continue
            consumer = mine if mine["role"] == "consumer" else other
            key = (other["project_id"], other["role"])
            found.setdefault(key, Partner(other["project_id"], other["role"], CONTRACT, mine["source_id"], consumer))
    for link in store.links(project_id):
        if link["consumer_project_id"] == project_id:
            key = (link["provider_project_id"], "provider")
        else:
            key = (link["consumer_project_id"], "consumer")
        found.setdefault(key, Partner(key[0], key[1], MATCHED_BY_PATH))
    return sorted(found.values(), key=lambda p: (p.role, p.project_id))


def skipped(reason: str) -> dict[str, Any]:
    """Failure clause 6: the cross-app part is skipped, and the report says why."""
    return {"state": "skipped", "reason": reason, "findings": []}


# --- revisions on the other side (clauses 33, 40) ---------------------------------------------------------

def _indexed_at(row: dict[str, Any]) -> str:
    # A revision is indexed when it turns ready; updated_at is that moment, created_at when it was registered.
    return str(row.get("updated_at") or row.get("created_at") or "")


def newest_ready(project_id: str, registry: Any, *, at: str | None = None) -> dict[str, Any] | None:
    """The project's newest ready committed revision, or the newest one indexed by ``at``."""
    rows = [row for row in registry.project_revisions(project_id)
            if row.get("state") == "ready" and row.get("revision_id") and row.get("source_kind") != "working_tree"]
    if at is not None:
        rows = [row for row in rows if _indexed_at(row) <= at]
    return max(rows, key=_indexed_at, default=None)


def consumer_window(consumer_id: str, provider_id: str, base_revision_id: str, candidate_revision_id: str,
                    registry: Any) -> dict[str, Any]:
    """Clause 40: the consumer revisions newest when the provider's base and candidate were indexed."""
    window: dict[str, Any] = {}
    for side, revision_id in (("base", base_revision_id), ("candidate", candidate_revision_id)):
        provider = registry.get_by_revision_id(provider_id, revision_id)
        consumer = newest_ready(consumer_id, registry, at=_indexed_at(provider)) if provider else None
        window[side] = consumer["revision_id"] if consumer else None
    return window


# --- address matching (clause 34) -------------------------------------------------------------------------

def _segments(path: str) -> list[str]:
    return [part for part in path.strip("/").split("/") if part]


def path_matches(address: str, template: str) -> bool:
    """``/api/orders/{id}`` matches the route ``/orders/{order}`` or ``/api/orders/{order}``: parameters match any
    segment, and a consumer's API prefix (``/api``) may sit in front of the provider's route."""
    mine, theirs = _segments(address), _segments(template)
    if not theirs or len(mine) < len(theirs):
        return False
    tail = mine[len(mine) - len(theirs):]
    for a, b in zip(tail, theirs):
        if not (a == b or (a.startswith("{") and a.endswith("}")) or (b.startswith("{") and b.endswith("}"))):
            return False
    return len(mine) == len(theirs) or len(mine) - len(theirs) <= 2


def match_operation(method: str, address: str, operations: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The provider operation (``method``, ``path``) a consumer address calls; the most specific one wins."""
    candidates = [op for op in operations
                  if (method in ("*", "") or str(op.get("method", "")).upper() in (method, "ANY", "*"))
                  and path_matches(address, str(op.get("path", "")))]
    return max(candidates, key=lambda op: _fit(address, op["path"]), default=None)


def _fit(address: str, template: str) -> tuple[int, int, int]:
    """How well an address fits a route: segments equal, then parameters facing parameters, then route length."""
    mine, theirs = _segments(address), _segments(template)
    tail = mine[len(mine) - len(theirs):]
    exact = sum(a == b for a, b in zip(tail, theirs))
    params = sum(a.startswith("{") and b.startswith("{") for a, b in zip(tail, theirs))
    return exact, params, len(theirs)


__all__ = ["CONTRACT", "MATCHED_BY_PATH", "Partner", "consumer_window", "match_operation", "newest_ready",
           "partners", "path_matches", "skipped"]
