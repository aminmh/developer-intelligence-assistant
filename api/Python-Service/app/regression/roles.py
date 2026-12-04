"""Code roles of changed symbols (@.archcore/regression/regression-report-triage.spec.md clauses 1-4).

Roles come from ``CodeRoleRecord`` rows (capability ``code_roles``); this module never names a
language or framework. A path no record matches is production code, so a missing provider makes
the check stricter, never quieter (@.archcore/regression/regression-verdicts-cover-production-code-only.adr.md).
"""

from __future__ import annotations

from collections import Counter
from fnmatch import fnmatchcase
from typing import Any, Iterable

PRODUCTION = "production"
TEST = "test"
MIGRATION = "migration"
GENERATED = "generated"
ROLES = (PRODUCTION, TEST, MIGRATION, GENERATED)


def _matches(path: str, pattern: str) -> bool:
    return path.startswith(pattern) if pattern.endswith("/") else fnmatchcase(path, pattern)


def role_for(path: str, records: Iterable[Any], prefix: str = "") -> tuple[str, str]:
    """``(role, source)`` for one file; the longest matching pattern wins.

    ``prefix`` is the application root inside the archive (``"app/"``); paths may carry it or not.
    """
    relative = path[len(prefix):] if prefix and path.startswith(prefix) else path
    best: Any = None
    for record in records:
        pattern = getattr(record, "pattern", "")
        if getattr(record, "role", None) not in ROLES or not pattern or not _matches(relative, pattern):
            continue
        if best is None or len(pattern) > len(best.pattern):
            best = record
    if best is None:
        return PRODUCTION, ""
    where = f"{best.source}:{best.line}" if best.line else best.source
    return best.role, f"{best.pattern} ({where})" if where else best.pattern


def is_production(row: dict[str, Any]) -> bool:
    """Rows of a report written before roles existed count as production (failure clause 3)."""
    return row.get("role", PRODUCTION) == PRODUCTION


def assign_roles(report: dict[str, Any], records: Iterable[Any], prefix: str = "") -> None:
    """Clauses 1-3: set ``role`` on each changed symbol and count roles in ``report["roles"]``.

    A non-production symbol loses any verdict set so far; it gets no verdict, count, review or
    ``uncovered`` entry, and says why in its evidence.
    """
    records = list(records)
    for row in report.get("symbols", []):
        role, source = role_for(row.get("path", ""), records, prefix)
        row["role"] = role
        if source:
            row["role_source"] = source
        if role != PRODUCTION:
            row["verdict"] = None
            row["evidence"] = [{"kind": "role", "reason": f"{role} code; not judged as a behavior change"}]
    counts = Counter(row["role"] for row in report.get("symbols", []))
    report["roles"] = {role: counts.get(role, 0) for role in ROLES}


def production_symbols(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for row in report.get("symbols", []) if is_production(row)]
