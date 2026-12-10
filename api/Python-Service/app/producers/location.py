"""Where a producer runs: on the project's remote worker or in the API.

Spec rules 14-15 and failure rule 4 of @.archcore/code-quality/language-fact-producers.spec.md.
The worker is used only when it advertises the producer at exactly the API's version, so output
never depends on whether a worker is configured. Where a producer ran is recorded in the report
but never enters a score hash.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class Location:
    ran_on: str                 # "worker" | "api" | "unavailable"
    reason: str = ""            # why the worker was not used, when it was configured

    def as_dict(self) -> dict[str, str]:
        out = {"ran_on": self.ran_on}
        if self.reason:
            out["reason"] = self.reason
        return out


def advertised_producers(capabilities: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The ``producers`` block of a worker's ``/v1/capabilities`` answer; empty for older workers."""
    if not isinstance(capabilities, Mapping):
        return {}
    block = capabilities.get("producers")
    if not isinstance(block, Mapping):
        return {}
    return {str(name): dict(entry) for name, entry in block.items() if isinstance(entry, Mapping)}


def choose_location(producer: str, local_version: str | None, capabilities: Mapping[str, Any] | None,
                    *, worker_configured: bool) -> Location:
    """Choose the worker on an exact, ready version match; otherwise the API when installed."""
    reason = ""
    if worker_configured:
        entry = advertised_producers(capabilities).get(producer)
        if entry is None:
            reason = f"The worker does not offer {producer}."
        elif entry.get("status") != "ready":
            reason = f"The worker's {producer} is {entry.get('status') or 'not ready'}."
        elif local_version is not None and str(entry.get("version")) != local_version:
            reason = (f"The worker's {producer} {entry.get('version')} differs from the API's {local_version}; "
                      "it ran in the API.")
        elif local_version is None:
            reason = f"The API has no {producer} installed to compare the worker's version with."
        else:
            return Location("worker")
    if local_version is not None:
        return Location("api", reason)
    return Location("unavailable", reason or f"{producer} is not installed in the API.")
