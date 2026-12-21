"""Agent attribution of commits (@.archcore/project-handoff/agent-work-log-and-attribution.spec.md, clauses 21-24, F2).

Descriptive only: attribution never decides access, verdicts or release-gate outcomes and is never a measure of people.
A commit without trailers is ``none``, never a statement that no agent was involved.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Iterable

AGENT_ASSISTED, AGENT_CLAIMED, NONE, UNKNOWN = "agent_assisted", "agent_claimed", "none", "unknown"
MAX_IDENTITIES = 50
DEFAULT_IDENTITIES = ("noreply@anthropic.com",)
_ADDRESS = re.compile(r"<([^<>\s]+@[^<>\s]+)>\s*$")
_IDENTITY = re.compile(r"^(?:[^@\s]+)?@[^@\s]+\.[^@\s]+$")


def clean_identities(value: Any) -> list[str]:
    """Settings validation: e-mail addresses or ``@domain`` suffixes, lowercased."""
    if not isinstance(value, list) or len(value) > MAX_IDENTITIES:
        raise ValueError(f"agentIdentities must be a list of at most {MAX_IDENTITIES} addresses or @domain suffixes.")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str) or not _IDENTITY.match(item.strip()) or len(item) > 200:
            raise ValueError("Each agent identity must be an e-mail address or an @domain suffix.")
        item = item.strip().lower()
        if item not in cleaned:
            cleaned.append(item)
    return cleaned


def configured_identities() -> list[str]:
    """Read on every call, so a changed list applies to later reads without rewriting metadata (clause 23)."""
    from infra.settings_store import settings_store

    try:
        return clean_identities(settings_store.get("agentIdentities", list(DEFAULT_IDENTITIES)))
    except ValueError:
        return list(DEFAULT_IDENTITIES)


def co_author_address(trailer: str) -> str | None:
    match = _ADDRESS.search(trailer or "")
    return match.group(1).lower() if match else None


def is_agent(address: str | None, identities: Iterable[str]) -> bool:
    """Clause 21: an exact address, or an ``@domain`` suffix, case-insensitively."""
    if not address:
        return False
    address = address.lower()
    return any(address == identity or (identity.startswith("@") and address.endswith(identity)) for identity in identities)


def attribute(commit: dict[str, Any], identities: Iterable[str], claimed: set[str]) -> str:
    """One commit's attribution: assisted by a trailer, claimed by a work-log entry, none, or unknown (F2)."""
    if commit.get("co_authors") is None:
        return UNKNOWN
    identities = list(identities)
    if any(is_agent(co_author_address(trailer), identities) for trailer in commit["co_authors"]):
        return AGENT_ASSISTED
    sha = (commit.get("sha") or "").lower()
    if sha and any(sha.startswith(prefix) for prefix in claimed):
        return AGENT_CLAIMED
    return NONE


def annotate(project_id: str, commits: list[dict[str, Any]], *,
             identities: Callable[[], list[str]] = configured_identities,
             claimed: Callable[[str], set[str]] | None = None) -> list[dict[str, Any]]:
    """The brief's commit annotator (handoff spec clause 39)."""
    if claimed is None:
        from handoff import work_log
        from handoff.store import HandoffStore

        def claimed(project: str) -> set[str]:
            return work_log.cited_commits(HandoffStore(), project)

    known, cited = identities(), claimed(project_id)
    return [{**commit, "attribution": attribute(commit, known, cited)} for commit in commits]
