"""Project boundary rules and their evaluation (@.archcore/regression/dependency-and-boundary-diff.spec.md 6-10, 13, F3).

A rule names a source and a target by module key or layer (``fnmatch`` patterns, e.g. ``Controller``
or ``src/Billing*``). ``forbid`` rejects any dependency from source to target; ``allow_only`` lets
the source depend on the target and nothing else. Findings are deterministic: a rule and an edge
decide them, never a model. A rule's version rises each time its content changes, so a report
names exactly which rule it applied.
"""

from __future__ import annotations

import hashlib
import json
import re
from fnmatch import fnmatchcase
from typing import Any

KINDS = ("forbid", "allow_only")
SEVERITIES = ("error", "warning")
MAX_RULES = 100
_PATTERN = re.compile(r"[A-Za-z0-9_.*?/\-\[\]]{1,200}")
_RULE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


class BoundaryRuleError(ValueError):
    """An invalid rule (HTTP 422, failure clause 3)."""


def _content(rule: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps({k: rule[k] for k in ("from", "to", "kind", "severity", "message")},
                                     sort_keys=True).encode()).hexdigest()


def validate(rules: Any, previous: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Normalized rules with versions: unchanged rules keep theirs, changed ones go up by one (clause 13)."""
    if not isinstance(rules, list):
        raise BoundaryRuleError("rules must be a list.")
    if len(rules) > MAX_RULES:
        raise BoundaryRuleError(f"A project may have at most {MAX_RULES} boundary rules.")
    before = {rule["rule_id"]: rule for rule in previous or []}
    seen: set[str] = set()
    out = []
    for index, raw in enumerate(rules):
        where = f"Rule {index + 1}"
        if not isinstance(raw, dict):
            raise BoundaryRuleError(f"{where} must be an object.")
        rule_id = raw.get("rule_id")
        if not isinstance(rule_id, str) or not _RULE_ID.fullmatch(rule_id):
            raise BoundaryRuleError(f"{where}: rule_id must be lower-case letters, digits, '-' or '_'.")
        if rule_id in seen:
            raise BoundaryRuleError(f"{where}: rule_id {rule_id} is used twice.")
        seen.add(rule_id)
        for side in ("from", "to"):
            pattern = raw.get(side)
            if not isinstance(pattern, str) or not _PATTERN.fullmatch(pattern):
                raise BoundaryRuleError(f"{where}: '{side}' must be a module or layer pattern "
                                        "(letters, digits, . / - _ and * ? [ ]).")
            if pattern.count("[") != pattern.count("]"):
                raise BoundaryRuleError(f"{where}: '{side}' has an unbalanced [ ].")
        if raw.get("kind") not in KINDS:
            raise BoundaryRuleError(f"{where}: kind must be one of {', '.join(KINDS)}.")
        if raw.get("severity", "error") not in SEVERITIES:
            raise BoundaryRuleError(f"{where}: severity must be one of {', '.join(SEVERITIES)}.")
        message = raw.get("message") or ""
        if not isinstance(message, str) or len(message) > 300:
            raise BoundaryRuleError(f"{where}: message must be text of at most 300 characters.")
        rule = {"rule_id": rule_id, "from": raw["from"], "to": raw["to"], "kind": raw["kind"],
                "severity": raw.get("severity", "error"), "message": message.strip()}
        old = before.get(rule_id)
        same = old is not None and _content(old) == _content(rule)
        rule["version"] = old["version"] if same else (old["version"] + 1 if old else 1)
        out.append(rule)
    return out


def _matches(pattern: str, module: str, layer: str) -> bool:
    return fnmatchcase(module, pattern) or bool(layer and fnmatchcase(layer, pattern))


def violates(rule: dict[str, Any], edge: dict[str, Any]) -> bool:
    if not _matches(rule["from"], edge["from"], edge.get("from_layer") or ""):
        return False
    to = _matches(rule["to"], edge["to"], edge.get("to_layer") or "")
    return to if rule["kind"] == "forbid" else not to


def evaluate(rules: list[dict[str, Any]], candidate_edges: list[dict[str, Any]],
             base_keys: set[tuple[str, str]]) -> list[dict[str, Any]]:
    """Clauses 6-10: one finding per rule and violating candidate edge; edges already in the base are advisory."""
    findings = []
    for rule in rules:
        for edge in candidate_edges:
            if not violates(rule, edge):
                continue
            existing = (edge["from"], edge["to"]) in base_keys
            effect = "advisory" if existing else "blocks" if rule["severity"] == "error" else "needs_acceptance"
            verb = "must not depend on" if rule["kind"] == "forbid" else "may depend only on"
            findings.append({
                "rule_id": rule["rule_id"], "version": rule["version"], "kind": rule["kind"],
                "severity": rule["severity"], "effect": effect, "existing": existing,
                "from": edge["from"], "to": edge["to"], "from_layer": edge.get("from_layer"),
                "to_layer": edge.get("to_layer"), "count": edge.get("count", 0), "examples": edge.get("examples", [])[:5],
                "message": rule["message"] or f"{rule['from']} {verb} {rule['to']}.",
            })
    order = {"blocks": 0, "needs_acceptance": 1, "advisory": 2}
    findings.sort(key=lambda f: (order[f["effect"]], f["rule_id"], f["from"], f["to"]))
    return findings
