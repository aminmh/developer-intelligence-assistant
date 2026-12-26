"""API paths across projects: which project calls which, and whether a called path is a given route."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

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


def path_segments(path: str) -> list[str]:
    return [part for part in path.strip("/").split("/") if part]


def path_matches(address: str, template: str) -> bool:
    """``/api/orders/{id}`` matches the route ``/orders/{order}`` or ``/api/orders/{order}``: parameters match any
    segment, and a consumer's API prefix (``/api``) may sit in front of the provider's route."""
    mine, theirs = path_segments(address), path_segments(template)
    if not theirs or len(mine) < len(theirs) or len(mine) - len(theirs) > 2:
        return False
    tail = mine[len(mine) - len(theirs):]
    for a, b in zip(tail, theirs):
        if not (a == b or is_parameter(a) or is_parameter(b)):
            return False
    if len(mine) == len(theirs):
        return True
    # With a prefix in front, the prefix must be fixed text and the route must share some fixed text with the
    # address: otherwise `/api/orders/{id}` would match `/invoices` through its parameter alone.
    prefix = mine[:len(mine) - len(theirs)]
    return not any(is_parameter(part) for part in prefix) and any(a == b and not is_parameter(a) for a, b in zip(tail, theirs))


def is_parameter(segment: str) -> bool:
    return segment.startswith("{") and segment.endswith("}")


def route_fit(address: str, template: str) -> tuple[int, int, int]:
    """How well an address fits a route: segments equal, then parameters facing parameters, then route length."""
    mine, theirs = path_segments(address), path_segments(template)
    tail = mine[len(mine) - len(theirs):]
    exact = sum(a == b for a, b in zip(tail, theirs))
    params = sum(a.startswith("{") and b.startswith("{") for a, b in zip(tail, theirs))
    return exact, params, len(theirs)


def path_key(path: Any) -> str:
    text = "/" + str(path or "").strip().strip("/")
    return re.sub(r"\{[^}/]+\}", "{}", text.lower())
