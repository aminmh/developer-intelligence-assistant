"""How a consumer's use of the API changed between two of its revisions, for the provider's developers.

Spec: @.archcore/frontend-assist/contract-change-notifications.spec.md (usage events).

The reverse of a contract change: the contract stayed put and the front end moved. Both revisions are
checked against the same contract version with ``consumer_report``; findings that appear only in the newer
one, and operations it starts or stops using, become items. Findings are compared without their line, so a
request that only moved within its file is not a change.
"""

from __future__ import annotations

import json
from typing import Any

from api_contracts.conformance import ContractIndex, consumer_report, match_calls

# Findings that tell the provider the front end expects something the contract does not give.
RISKY_CODES = {
    "unknown_operation": "calls an endpoint the contract does not define",
    "method_not_in_contract": "uses a method the contract does not define for this path",
    "unknown_body_property": "sends a body property the contract does not define",
    "unknown_query_parameter": "sends a query parameter the contract does not define",
    "model_property_not_in_contract": "expects response properties the contract does not define",
    "deprecated_operation": "now depends on a deprecated operation",
}
MAX_ITEMS = 500


def _key(finding: dict[str, Any]) -> tuple:
    where = finding.get("location") or {}
    return (finding["code"], finding.get("operation"), json.dumps(finding.get("evidence") or {}, sort_keys=True),
            where.get("file"), where.get("symbol"))


def _uses(ui_map: dict[str, Any], model: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Operation key -> the first call (in file order) that uses it."""
    calls = ui_map.get("http_calls") or []
    matched, _prefix = match_calls(ContractIndex(model), calls)
    uses: dict[str, dict[str, Any]] = {}
    for call in sorted(calls, key=lambda c: (c.get("file") or "", c.get("line") or 0)):
        key = (matched.get(call["id"]) or (None, None))[1]
        if key and key not in uses:
            uses[key] = call
    return uses


def _where(call: dict[str, Any]) -> dict[str, Any]:
    return {"file": call.get("file"), "line": call.get("line"), "symbol": call.get("symbol") or ""}


def usage_items(old_ui_map: dict[str, Any], new_ui_map: dict[str, Any], model: dict[str, Any],
                consumer: str) -> list[dict[str, Any]]:
    """Items for a ``usage`` event: risky new findings first, then operations newly used or dropped."""
    old_keys = {_key(finding) for finding in consumer_report(old_ui_map, model)["findings"]}
    items: list[dict[str, Any]] = []
    for finding in consumer_report(new_ui_map, model)["findings"]:
        meaning = RISKY_CODES.get(finding["code"])
        if meaning is None or _key(finding) in old_keys:
            continue
        evidence = finding.get("evidence") or {}
        subject = finding.get("operation") or evidence.get("request") or evidence.get("schema") or ""
        detail = evidence.get("property") or evidence.get("parameter") or ", ".join(evidence.get("properties") or [])
        items.append({"severity": "risky", "code": finding["code"], "operation": finding.get("operation"),
                      "pointer": detail or None, "location": finding.get("location") or {},
                      "message": f"{consumer} {meaning}: {subject}{f' ({detail})' if detail else ''}".strip()})
    old_uses, new_uses = _uses(old_ui_map, model), _uses(new_ui_map, model)
    for key in sorted(set(new_uses) - set(old_uses)):
        items.append({"severity": "safe", "code": "operation_now_used", "operation": key, "pointer": None,
                      "location": _where(new_uses[key]), "message": f"{consumer} started using {key}."})
    for key in sorted(set(old_uses) - set(new_uses)):
        items.append({"severity": "safe", "code": "operation_no_longer_used", "operation": key, "pointer": None,
                      "location": _where(old_uses[key]), "message": f"{consumer} no longer uses {key}."})
    return items[:MAX_ITEMS]
