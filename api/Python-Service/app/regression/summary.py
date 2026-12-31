"""Summary and paged rows over a stored regression report.

Contract: @.archcore/regression/regression-report-triage.spec.md clauses 7-12, failure clauses 2-3.
The stored report stays complete (the agent tool and verification read it); a client reads the
check's summary and asks for each section's rows a page at a time, so a report of thousands of
rows never reaches the browser whole.
"""

from __future__ import annotations

from typing import Any

from index.graph_gaps import explain
from regression.coverage import _SEVERITY
from regression.model import SUSPECTED_REGRESSION, verdict_counts
from regression.roles import PRODUCTION, ROLES, is_production

MAX_ATTENTION = 20
MAX_LIMIT = 100
DEFAULT_LIMIT = 50
SIZE_WARNING_SYMBOLS = 500  # [assumption] past this many changed production symbols a review says little
SECTIONS = ("routes", "symbols", "packages", "rules", "other_requests", "dependencies")
# Arrays a check read leaves out; their rows come from ``rows``.
ROW_KEYS = ("routes", "symbols", "uncovered", "impacted", "tests", "package_changes", "replay_other", "module_edges",
            "boundary_findings")

# Confirmed evidence first, then static facts, then model judgments, then upgrades to read about.
ATTENTION_KINDS = ("replay_difference", "breaking_contract", "rule_error", "boundary_violation", "removed_while_called",
                   "suspected_regression", "package_upgrade")
IMPACT_REASONS = {
    "limit_nodes": "The impact walk stopped at its node limit, so some affected code may be missing.",
    "limit_depth": "The impact walk stopped at its depth limit, so distant callers may be missing.",
    "lsp_partial": "The language server resolved only part of the references.",
    "references_pending": "References are still being found in the background; some callers can be missing.",
    "references_failed": "References could not be found in the background; some callers can be missing.",
    "references_stopped": "Finding references in the background was stopped; some callers can be missing.",
    "lsp_unavailable": "No language server was available, so references come from the index alone.",
}


class RowsRequestError(ValueError):
    """A rows request the API refuses with 422 (failure clause 2)."""


def check_head(report: dict[str, Any]) -> dict[str, Any]:
    """The report without row arrays (clause 7); rule findings are rows too."""
    head = {key: value for key, value in report.items() if key not in ROW_KEYS}
    rules = report.get("static_rule_changes")
    if isinstance(rules, dict):
        head["static_rule_changes"] = {key: value for key, value in rules.items() if key not in ("introduced", "fixed")}
    return head


def _route_name(row: dict[str, Any]) -> str:
    return f"{row.get('method', '')} {row.get('path', '')}".strip()


def _item(kind: str, title: str, detail: str, section: str, query: str, path: str | None = None,
          line: int | None = None) -> dict[str, Any]:
    return {"kind": kind, "title": title, "detail": detail, "section": section, "query": query,
            "path": path, "line": line}


def attention(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Clause 8: every item a developer should look at before merging, most severe first."""
    items: list[dict[str, Any]] = []
    for route in report.get("routes", []):
        replay = route.get("replay") or {}
        if replay.get("differing"):
            name = _route_name(route)
            items.append(_item("replay_difference", name, f"{replay['differing']} of {replay.get('probes', 0)} "
                               "replayed requests answer differently.", "routes", route.get("path", ""),
                               route.get("handler_path"), route.get("handler_line")))
    for other in report.get("replay_other", []):
        if other.get("equal") is False:
            name = f"{other.get('method', '')} {other.get('path', '')}"
            items.append(_item("replay_difference", name, "A replayed request outside the changed routes answers "
                               "differently.", "other_requests", other.get("path", "")))
    for change in report.get("contract_changes", []):
        if change.get("severity") == "breaking":
            items.append(_item("breaking_contract", change.get("operation") or "API contract", change.get("message", ""),
                               "contract", change.get("operation") or ""))
    rules = report.get("static_rule_changes") or {}
    for finding in rules.get("introduced") or []:
        if finding.get("severity") == "ERROR":
            items.append(_item("rule_error", finding.get("rule", "rule"), finding.get("message", ""), "rules",
                               finding.get("file", ""), finding.get("file"), finding.get("line")))
    for item in report.get("boundary_findings") or []:
        if item.get("effect") in ("blocks", "needs_acceptance"):
            items.append(_item("boundary_violation", f"{item.get('from')} → {item.get('to')}",
                               f"{item.get('message')} (rule {item.get('rule_id')} v{item.get('version')})",
                               "dependencies", item.get("from", "")))
    for row in report.get("symbols", []):
        if not is_production(row) or row.get("verdict") != SUSPECTED_REGRESSION:
            continue
        removed = any(e.get("reason") == "removed while still called" for e in row.get("evidence", []))
        kind = "removed_while_called" if removed else "suspected_regression"
        detail = ("Removed, but other code still calls it." if removed
                  else "The model judged that its behavior changed (a judgment, not proof).")
        items.append(_item(kind, row.get("fqn", ""), detail, "symbols", row.get("fqn", ""), row.get("path"),
                           row.get("line")))
    for package in report.get("package_changes", []):
        if not package.get("dev") and package.get("change") in ("major", "downgrade"):
            items.append(_item("package_upgrade", package.get("name", ""),
                               f"{package.get('change')}: {package.get('from') or '—'} → {package.get('to') or '—'}",
                               "packages", package.get("name", "")))
    rank = {kind: index for index, kind in enumerate(ATTENTION_KINDS)}
    return sorted(items, key=lambda item: rank[item["kind"]])


def build_summary(report: dict[str, Any]) -> dict[str, Any]:
    """Clauses 7-11 and failure clause 3: what a developer reads before any detail tab."""
    symbols = report.get("symbols", [])
    production = [row for row in symbols if is_production(row)]
    items = attention(report)
    review = report.get("review") or {}
    eligible = sum(1 for row in production if row.get("change") == "modified")
    impact = report.get("impact") or {}
    reasons = [IMPACT_REASONS.get(reason) or explain(str(reason)) or str(reason).replace("_", " ") for reason in impact.get("coverage_reasons") or []]
    if impact.get("truncated") and not reasons:
        reasons.append("The impact walk was cut short, so some affected code may be missing.")
    rules = report.get("static_rule_changes") or {}
    uncovered = report.get("uncovered", [])
    roles_known = "roles" in report
    summary = {
        "counts": verdict_counts(report),
        "roles": report.get("roles") or {role: (len(symbols) if role == PRODUCTION else 0) for role in ROLES},
        "roles_known": roles_known,
        "attention": items[:MAX_ATTENTION],
        "attention_total": len(items),
        "review": {"reviewed": review.get("reviewed", 0), "eligible": eligible, "skipped": review.get("skipped", 0),
                   "reason": review.get("reason")},
        "impact": {"coverage": report.get("coverage"), "reasons": reasons},
        "sections": {
            "routes": len(report.get("routes", [])),
            "symbols": len(production),
            "support": len(symbols) - len(production),
            "packages": len(report.get("package_changes", [])),
            "rules": len(rules.get("introduced") or []) + len(rules.get("fixed") or []),
            "other_requests": len(report.get("replay_other", [])),
            "dependencies": sum((report.get("module_edges") or {}).get("counts", {}).get(k, 0) for k in ("added", "removed")),
        },
        "uncovered": {"routes": sum(1 for u in uncovered if u.get("kind") == "route"),
                      "symbols": sum(1 for u in uncovered if u.get("kind") == "symbol")},
        "size_warning": None,
        "notes": [],
    }
    if len(production) > SIZE_WARNING_SYMBOLS:
        summary["size_warning"] = (f"{len(production):,} production symbols changed between these revisions. A review of "
                                   "this many changes says little; compare with a closer base revision.")
    if not roles_known and symbols:
        summary["notes"].append("This check ran before test and migration code was told apart; run it again to "
                                "leave that code out of the verdicts.")
    return summary


# --- rows (clause 12) -----------------------------------------------------------------------------------

def _text(*values: Any) -> str:
    return " ".join(str(value) for value in values if value).lower()


def _by_severity(row: dict[str, Any]) -> tuple:
    return (_SEVERITY.get(row.get("verdict"), len(_SEVERITY)), row.get("path") or row.get("handler_path") or "",
            row.get("line") or row.get("handler_line") or 0)


def _covered(row: dict[str, Any], coverage: str | None) -> bool:
    if not coverage:
        return True
    present = row.get("coverage") or []
    return not present if coverage == "none" else coverage in present


def _verdict_counts(rows: list[dict[str, Any]], key: str = "verdict") -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        value = row.get(key) or "none"
        counts[value] = counts.get(value, 0) + 1
    return counts


def _section_rows(report: dict[str, Any], section: str, role: str | None, q: str,
                  coverage: str | None) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
    """Rows of one section after every filter but the facet one, the facet key, and extra facets."""
    extra: dict[str, Any] = {}
    if section == "routes":
        rows = [row for row in report.get("routes", []) if _covered(row, coverage)
                and (not q or q in _text(row.get("method"), row.get("path"), row.get("handler_path"), row.get("fqn")))]
        return rows, "verdict", extra
    if section == "symbols":
        matching = [row for row in report.get("symbols", []) if _covered(row, coverage)
                    and (not q or q in _text(row.get("fqn"), row.get("path")))]
        extra["roles"] = _verdict_counts([{"role": row.get("role", PRODUCTION)} for row in matching], "role")
        wanted = role or PRODUCTION
        rows = matching if wanted == "all" else [row for row in matching if row.get("role", PRODUCTION) == wanted]
        return rows, "verdict", extra
    if section == "packages":
        rows = [row for row in report.get("package_changes", []) if not q or q in _text(row.get("name"))]
        return rows, "change", extra
    if section == "rules":
        rules = report.get("static_rule_changes") or {}
        rows = [{**finding, "state": state} for state in ("introduced", "fixed") for finding in rules.get(state) or []]
        rows = [row for row in rows if not q or q in _text(row.get("rule"), row.get("file"), row.get("message"))]
        return rows, "state", extra
    if section == "dependencies":
        edges = report.get("module_edges") or {}
        broken: dict[tuple[str, str], list[str]] = {}
        for item in report.get("boundary_findings") or []:
            broken.setdefault((item.get("from"), item.get("to")), []).append(item.get("rule_id"))
        rows = [{**edge, "state": state, "violates": sorted(broken.get((edge["from"], edge["to"]), []))}
                for state in ("added", "removed") for edge in edges.get(state) or []]
        rows = [row for row in rows if not q or q in _text(row.get("from"), row.get("to"), row.get("from_layer"),
                                                            row.get("to_layer"))]
        return rows, "state", extra
    rows = [row for row in report.get("replay_other", []) if not q or q in _text(row.get("method"), row.get("path"))]
    return rows, "verdict", extra


_PACKAGE_ORDER = {"downgrade": 0, "major": 1, "removed": 2, "added": 3, "minor": 4, "changed": 5, "patch": 6}


def _sorted(section: str, rows: list[dict[str, Any]], sort: str) -> list[dict[str, Any]]:
    if section == "packages":
        return sorted(rows, key=lambda row: (bool(row.get("dev")), _PACKAGE_ORDER.get(row.get("change"), 9),
                                             row.get("name") or ""))
    if section == "dependencies":
        return sorted(rows, key=lambda row: (not row["violates"], row["state"] != "added", row["from"], row["to"]))
    if section == "rules":
        return sorted(rows, key=lambda row: (row["state"] != "introduced", row.get("severity") != "ERROR",
                                             row.get("file") or "", row.get("line") or 0))
    if sort == "path":
        return sorted(rows, key=lambda row: (row.get("path") or row.get("handler_path") or "",
                                             row.get("line") or row.get("handler_line") or 0, row.get("fqn") or ""))
    return sorted(rows, key=_by_severity)


def rows(report: dict[str, Any], section: str, *, verdict: str | None = None, role: str | None = None,
         coverage: str | None = None, q: str | None = None, sort: str = "severity", offset: int = 0,
         limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    """One page of a section's rows with every given filter applied, the total, and facet counts.

    ``verdict`` filters on the section's facet: a verdict for routes, symbols and other requests,
    the change kind for packages, ``introduced`` or ``fixed`` for rules.
    """
    if section not in SECTIONS:
        raise RowsRequestError(f"Unknown section {section!r}; use one of {', '.join(SECTIONS)}.")
    if not isinstance(limit, int) or limit < 1 or limit > MAX_LIMIT:
        raise RowsRequestError(f"limit must be between 1 and {MAX_LIMIT}.")
    if not isinstance(offset, int) or offset < 0:
        raise RowsRequestError("offset must be 0 or more.")
    if role and role != "all" and role not in ROLES:
        raise RowsRequestError(f"Unknown role {role!r}.")
    if sort not in ("severity", "path"):
        raise RowsRequestError("sort must be severity or path.")
    if coverage and coverage not in ("none", "test", "runtime", "replay", "route"):
        raise RowsRequestError(f"Unknown coverage filter {coverage!r}.")
    matching, facet, extra = _section_rows(report, section, role, (q or "").strip().lower(), coverage)
    counts = _verdict_counts(matching, facet)
    if verdict:
        matching = [row for row in matching if (row.get(facet) or "none") == verdict]
    ordered = _sorted(section, matching, sort)
    return {"section": section, "total": len(ordered), "offset": offset, "limit": limit,
            "rows": ordered[offset:offset + limit], "counts": counts, **extra}
