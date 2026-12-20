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

import json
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
    if not theirs or len(mine) < len(theirs) or len(mine) - len(theirs) > 2:
        return False
    tail = mine[len(mine) - len(theirs):]
    for a, b in zip(tail, theirs):
        if not (a == b or _param(a) or _param(b)):
            return False
    if len(mine) == len(theirs):
        return True
    # With a prefix in front, the prefix must be fixed text and the route must share some fixed text with the
    # address: otherwise `/api/orders/{id}` would match `/invoices` through its parameter alone.
    prefix = mine[:len(mine) - len(theirs)]
    return not any(_param(part) for part in prefix) and any(a == b and not _param(a) for a, b in zip(tail, theirs))


def _param(segment: str) -> bool:
    return segment.startswith("{") and segment.endswith("}")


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


# --- what the provider sends: recordings (clause 36) ------------------------------------------------------

def recorded_responses(project_id: str, *, store: Any, recordings: Any) -> list[dict[str, Any]]:
    """The newest recorded baseline's responses: method, route template, status, content type and body bytes."""
    for baseline in store.list_baselines(project_id):           # newest first
        run = store.latest_run(project_id, baseline["baseline_id"], "baseline")
        if not run:
            continue
        out = []
        for probe in store.get_probes(project_id, baseline["baseline_id"]):
            record = recordings.load(project_id, baseline["baseline_id"], run["run_id"], probe["probe_id"], 1)
            if not record or record.get("status") is None:
                continue
            headers = {str(k).lower(): v for k, v in (record.get("headers") or {}).items()}
            out.append({"method": str(probe.get("method") or "GET").upper(),
                        "path": probe.get("template") or probe.get("path") or "",
                        "status": record["status"], "content_type": headers.get("content-type", ""),
                        "body": record.get("body"), "baseline_id": baseline["baseline_id"],
                        "recorded_at": run.get("finished_at")})
        return out
    return []


def body_shape(body: bytes | None) -> dict[str, str] | None:
    """The shape of a recorded JSON body, as mocks record theirs; None when it is not JSON."""
    from agent.plugins.languages.javascript.mocks import json_shape

    if not body:
        return None
    try:
        value = json.loads(body)
    except ValueError:
        return None
    return dict(json_shape(value).result())


# --- mock drift (clauses 35-36, Failure 7) -----------------------------------------------------------------

def mock_address(mock: Any, calls: list[dict[str, Any]]) -> tuple[str, str] | None:
    """(method, address) a mock fakes: its own, or for a module mock the request its client function makes."""
    if mock.address:
        return mock.method, mock.address
    if not mock.client or "#" not in mock.client:
        return None
    module, name = mock.client.split("#", 1)
    stem = module.rsplit(".", 1)[0]
    for call in calls:
        file, symbol = str(call.get("file") or ""), str(call.get("symbol") or "")
        same_file = file == module or file.rsplit(".", 1)[0] == stem or (module and module.endswith("/" + file))
        if same_file and call.get("url") and (symbol == name or symbol.endswith("." + name) or name.endswith("." + symbol)):
            return str(call.get("method") or "*").upper(), str(call["url"])
    return None


_JSON_TYPES = {"integer": "number", "number": "number", "string": "string", "boolean": "boolean",
               "array": "array", "object": "object", "null": "null"}


def schema_type(schema: Any, schemas: dict[str, Any], segments: list[str]) -> set[str] | None:
    """The JSON types the schema allows at ``segments``; None when the schema cannot tell."""
    from api_contracts.conformance import _resolve

    node: Any = schema
    for segment in segments:
        node = _resolve(node, schemas)
        if not node:
            return None
        if segment == "[]":
            node = node.get("items")
        else:
            node = (node.get("properties") or {}).get(segment)
        if node is None:
            return None
    node = _resolve(node, schemas)
    if not node:
        return None
    declared = node.get("type")
    kinds = set(declared) if isinstance(declared, list) else {declared} if declared else set()
    if not kinds and ("properties" in node):
        kinds = {"object"}
    if not kinds:
        return None
    allowed = {_JSON_TYPES.get(kind, kind) for kind in kinds}
    if node.get("nullable"):
        allowed.add("null")
    return allowed


def _against_schema(shape: dict[str, str], schema: Any, schemas: dict[str, Any]) -> list[str]:
    from api_contracts.conformance import field_segments, field_status

    problems = []
    for path, kind in sorted(shape.items()):
        segments = field_segments(path)
        if field_status(schema, schemas, segments) == "unknown":
            problems.append(f"{path} is not in the response")
            continue
        allowed = schema_type(schema, schemas, segments)
        if allowed and kind not in ("unknown",) and kind not in allowed:
            problems.append(f"{path} is {kind}, the contract says {'/'.join(sorted(allowed))}")
    return problems


def _against_recording(shape: dict[str, str], recorded: dict[str, str]) -> list[str]:
    problems = []
    for path, kind in sorted(shape.items()):
        if path not in recorded:
            # Only where the recording shows that object's fields: an empty recorded list tells nothing.
            parent = path.rsplit(".", 1)[0] if "." in path else ""
            if not parent or any(other.startswith(parent + ".") for other in recorded):
                problems.append(f"{path} is not in the recorded response")
            continue
        if kind != "unknown" and recorded[path] != kind and "null" not in (kind, recorded[path]):
            problems.append(f"{path} is {kind}, the recording has {recorded[path]}")
    return problems


def _describe(mock: Any) -> str:
    fields = ", ".join(f"{path}: {kind}" for path, kind in mock.shape[:8])
    return f"{mock.source} {mock.method} {mock.address or mock.client} → {mock.status or '?'} {{{fields}}}"


def mock_drift(cases: list[Any], *, calls: list[dict[str, Any]], other: dict[str, Any],
               model: dict[str, Any] | None = None, recorded: list[dict[str, Any]] | None = None
               ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(``mock_drift`` findings, unresolved mocks). With ``model`` (the contract version the consumer resolves to)
    findings are confirmed; with only ``recorded`` responses they are probable."""
    from api_contracts.conformance import ContractIndex, _status_declared, match_calls, response_schema

    from testguard.compare import CONFIRMED, PROBABLE

    resolved: list[tuple[Any, Any, str, str]] = []
    unresolved: list[dict[str, Any]] = []
    for case in cases:
        for mock in getattr(case, "api_mocks", ()) or ():
            where = mock_address(mock, calls)
            if where is None or not mock.resolved:
                unresolved.append({"file": mock.file or case.file, "test_id": case.test_id, "line": mock.line,
                                   "source": mock.source, "reason": "address or body built at run time"
                                   if where is not None or mock.address else "the mocked function makes no known request"})
                continue
            resolved.append((case, mock, *where))
    findings: list[dict[str, Any]] = []
    if model is not None:
        index = ContractIndex(model)
        pseudo = [{"id": i, "method": method if method != "*" else "GET", "url": address}
                  for i, (_c, _m, method, address) in enumerate(resolved)]
        matched, _prefix = match_calls(index, pseudo)
        for i, (case, mock, method, address) in enumerate(resolved):
            path, key = matched.get(i, (None, None))
            if key is None and path is not None and method == "*":
                key = next(iter(index.paths[path].values()), None)
            if key is None:
                continue
            operation = model["operations"][key]
            problems = []
            if mock.status is not None and not _status_declared(operation.get("responses") or {}, mock.status):
                problems.append(f"status {mock.status} is not a documented response")
            schema = response_schema(operation) if (mock.status or 200) < 300 else None
            if schema is not None and mock.shape:
                problems += _against_schema(dict(mock.shape), schema, model.get("schemas") or {})
            if problems:
                findings.append(_drift(case, mock, key, problems, other, CONFIRMED, "contract"))
    elif recorded:
        for case, mock, method, address in resolved:
            matches = [r for r in recorded if path_matches(address, r["path"])
                       and (method == "*" or r["method"] == method)]
            if not matches:
                continue
            best = max(matches, key=lambda r: (_fit(address, r["path"]), r["status"] == mock.status))
            problems = []
            statuses = {r["status"] for r in matches if r["method"] == best["method"] and r["path"] == best["path"]}
            if mock.status is not None and 200 <= mock.status < 300 and statuses and not any(200 <= s < 300 for s in statuses):
                problems.append(f"status {mock.status}, the recording answered {sorted(statuses)}")
            shape = body_shape(best["body"])
            if shape is not None and mock.shape and 200 <= (mock.status or 200) < 300:
                problems += _against_recording(dict(mock.shape), shape)
            if problems:
                findings.append(_drift(case, mock, f"{best['method']} {best['path']}", problems, other, PROBABLE,
                                       "recording"))
    return findings, unresolved


def _drift(case: Any, mock: Any, operation: str, problems: list[str], other: dict[str, Any], confidence: str,
           against: str) -> dict[str, Any]:
    from testguard.compare import MOCK_DRIFT, _finding

    row = _finding(MOCK_DRIFT, confidence, mock.file or case.file, case.test_id, mock.line,
                   f"{against}: " + "; ".join(problems), _describe(mock),
                   key=f"{operation}|{mock.line}|{mock.source}", reaches=[operation],
                   language=getattr(case, "language", ""), runner=getattr(case, "runner", ""))
    row["other_side"] = {**other, "operation": operation}
    row["fields"] = [problem.split(" ", 1)[0] for problem in problems if not problem.startswith("status")]
    return row


# --- the consumer side of a regression check (clauses 33, 35-36, Failure 6) --------------------------------

def consumer_checks(project_id: str, revision_id: str | None, *, contracts: Any = None, registry: Any = None,
                    regression_store: Any = None, recordings: Any = None,
                    ui_map_loader: Any = None) -> Callable[[list[Any]], tuple[list[dict[str, Any]], dict[str, Any]]]:
    """A step for the weakened-test check of a consumer revision: its test mocks against each provider."""

    def run(cases: list[Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        nonlocal contracts, registry, regression_store, recordings, ui_map_loader
        if contracts is None:
            from api_contracts.store import default_store
            contracts = default_store()
        providers = [p for p in partners(project_id, contracts) if p.role == "provider"]
        if not providers:
            return [], skipped("No provider is linked to this project: attach the API contract it consumes, or "
                               "link the back end project, to compare its test mocks with the back end.")
        if not any(getattr(case, "api_mocks", ()) for case in cases):
            return [], {"state": "done", "reason": "No test of this revision mocks an API response.", "providers": [],
                        "unresolved_mocks": []}
        if registry is None:
            from telemetry.registry import default_registry
            registry = default_registry()
        if ui_map_loader is None:
            from projects.frontend.service import ui_map_for_revision as ui_map_loader
        try:
            calls = (ui_map_loader(project_id, revision_id) or {}).get("http_calls") or []
        except Exception:  # noqa: BLE001 — module mocks need the UI map; addressed mocks do not
            calls = []
        findings: list[dict[str, Any]] = []
        compared: list[dict[str, Any]] = []
        unresolved: list[dict[str, Any]] = []
        for partner in providers:
            other_revision = newest_ready(partner.project_id, registry)
            if other_revision is None:
                compared.append({"project_id": partner.project_id, "matched_by": partner.matched_by,
                                 "state": "skipped", "reason": "The provider has no indexed revision."})
                continue
            other = {"project_id": partner.project_id, "revision_id": other_revision["revision_id"]}
            if partner.matched_by == CONTRACT:
                version = contracts.resolve(partner.consumer_attachment, with_model=True)
                if version is None:
                    compared.append({**other, "matched_by": CONTRACT, "state": "skipped",
                                     "reason": "The contract has no valid version to compare with."})
                    continue
                rows, unresolved = mock_drift(cases, calls=calls, model=version["model"],
                                              other={**other, "contract_version_id": version["version_id"]})
                compared.append({**other, "matched_by": CONTRACT, "state": "done", "against": "contract",
                                 "contract_version_id": version["version_id"]})
            else:
                if regression_store is None:
                    from regression.store import RegressionStore
                    regression_store = RegressionStore()
                if recordings is None:
                    from regression.recordings import Recordings
                    recordings = Recordings()
                recorded = recorded_responses(partner.project_id, store=regression_store, recordings=recordings)
                if not recorded:
                    compared.append({**other, "matched_by": MATCHED_BY_PATH, "state": "skipped",
                                     "reason": "The provider has no recorded baseline to compare mocks with."})
                    continue
                rows, unresolved = mock_drift(cases, calls=calls, recorded=recorded,
                                              other={**other, "baseline_id": recorded[0]["baseline_id"]})
                compared.append({**other, "matched_by": MATCHED_BY_PATH, "state": "done", "against": "recording",
                                 "baseline_id": recorded[0]["baseline_id"]})
            findings += rows
        return findings, {"state": "done", "providers": compared, "unresolved_mocks": unresolved[:50],
                          "reason": ""}

    return run


# --- the provider side: two-sided escalation (clauses 38-40) -----------------------------------------------

def _field_of_diff(path: str) -> str:
    """``$.items[0].sku`` → ``items[].sku`` (the notation of mock shapes and field reads)."""
    out, i, text = [], 0, path[1:] if path.startswith("$") else path
    while i < len(text):
        if text[i] == "[":
            end = text.find("]", i)
            end = len(text) - 1 if end < 0 else end
            inner = text[i + 1:end]
            out.append("[]" if inner.isdigit() else "." + inner.strip('"'))
            i = end + 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out).lstrip(".")


def _quoted_keys(text: str) -> set[str]:
    """Keys written as ``'name' =>``, ``"name":`` or ``name:`` in an expected value."""
    keys, word, quote = set(), "", ""
    i = 0
    while i < len(text):
        char = text[i]
        if quote:
            if char == quote:
                rest = text[i + 1:].lstrip()
                if rest.startswith(":") or rest.startswith("=>"):
                    keys.add(word)
                quote, word = "", ""
            else:
                word += char
        elif char in "'\"":
            quote, word = char, ""
        elif char.isalnum() or char == "_":
            word += char
        else:
            if word and char == ":" and not text[i + 1:i + 2] == ":":
                keys.add(word)
            word = ""
        i += 1
    return {key for key in keys if key and not key.isdigit()}


def old_fields(finding: dict[str, Any], route: dict[str, Any] | None) -> list[str]:
    """Response fields the provider's change took away: replay differences where the base had the field and the
    candidate does not, and keys the old expected value names that the new one does not. A field whose value
    changed is not one: a front end reading it is expected to."""
    found: set[str] = set()
    for row in ((route or {}).get("replay") or {}).get("differences") or []:
        for diff in row.get("differences") or []:
            if diff.get("where") == "body" and diff.get("base") != "<missing>" and diff.get("candidate") == "<missing>" \
                    and str(diff.get("path", "")).startswith("$"):
                field_path = _field_of_diff(str(diff["path"]))
                if field_path:
                    found.add(field_path)
    found |= _quoted_keys(str(finding.get("before") or "")) - _quoted_keys(str(finding.get("after") or ""))
    return sorted(found)[:20]


def _mocks_for(cases: list[Any], method: str, path: str, calls: list[dict[str, Any]]) -> list[tuple[Any, Any]]:
    out = []
    for case in cases:
        for mock in getattr(case, "api_mocks", ()) or ():
            where = mock_address(mock, calls)
            if where and (where[0] in ("*", method) or method in ("ANY", "*")) and path_matches(where[1], path):
                out.append((case, mock))
    return out


def _has_field(shape: Any, field_path: str) -> bool:
    from api_contracts.conformance import reads_field

    return any(reads_field(path, field_path) for path, _kind in shape or ())


def escalate(report: dict[str, Any], *, consumers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Clauses 38-39 on the ``test_changes`` findings of a provider check. Each consumer is
    ``{"project_id", "window": {"base", "candidate"}, "ui_map", "cases", "base_cases"}`` (maps and test cases of
    its window revisions). Returns what was compared, per consumer."""
    from api_contracts.conformance import Reach, reads_field

    from testguard.compare import CONFIRMED, EXPECTATION_CHANGED

    section = report.get("test_changes") or {}
    routes = {f"{r.get('method') or 'ANY'} {r.get('path')}".strip(): r for r in report.get("routes") or []}
    compared = []
    for consumer in consumers:
        ui_map = consumer.get("ui_map") or {}
        calls = ui_map.get("http_calls") or []
        reach = Reach(ui_map)
        touched = 0
        for finding in section.get("findings") or []:
            if finding.get("signal") != EXPECTATION_CHANGED:
                continue
            for name in finding.get("reaches") or []:
                method, _, path = name.partition(" ")
                if not path.startswith("/"):
                    continue
                fields = old_fields(finding, routes.get(name))
                sites = [c for c in calls if c.get("url") and (method in ("ANY", "*") or str(c.get("method", "")).upper()
                         in (method, "*")) and path_matches(str(c["url"]), path)]
                mocks_now = _mocks_for(consumer.get("cases") or [], method, path, calls)
                mocks_before = _mocks_for(consumer.get("base_cases") or [], method, path, calls)
                if not sites and not mocks_now:
                    continue
                seen = reach.of(sites) if sites else {"components": [], "routes": []}
                reads = sorted({read["path"] for component in ui_map.get("components") or []
                                for read in component.get("field_reads") or []
                                if read.get("call") in {s.get("id") for s in sites}
                                and any(reads_field(read["path"], f) for f in fields)})
                stale = [{"file": mock.file or case.file, "line": mock.line, "test": case.test_id}
                         for case, mock in mocks_now if any(_has_field(mock.shape, f) for f in fields)]
                matched = [f for f in fields if any(_has_field(m.shape, f) for _c, m in mocks_before)
                           and not any(_has_field(m.shape, f) for _c, m in mocks_now)]
                if not (reads or stale or matched):
                    continue
                touched += 1
                other = {"project_id": consumer["project_id"], "revision_id": consumer["window"].get("candidate"),
                         "base_revision_id": consumer["window"].get("base"), "operation": name, "fields": fields,
                         "components": [{"name": c["name"], "file": c["file"]} for c in seen["components"]][:20],
                         "pages": seen["routes"][:20], "reads_old_field": reads, "stale_mocks": stale[:20],
                         "coordinated": bool(matched), "coordinated_fields": matched}
                if reads or stale:
                    finding["confidence"] = CONFIRMED
                previous = finding.get("other_side")
                if previous and previous.get("project_id") != other["project_id"] and previous.get("_escalated"):
                    # More than one front end: the first stays the other side; the rest are named with it.
                    previous.setdefault("also", []).append({k: other[k] for k in (
                        "project_id", "revision_id", "reads_old_field", "stale_mocks", "coordinated")})
                    previous["coordinated"] = previous["coordinated"] or other["coordinated"]
                else:
                    finding["other_side"] = {**other, "_escalated": True}
                if matched:
                    finding["behavior_routes"] = sorted({*finding.get("behavior_routes", []), name})
        compared.append({"project_id": consumer["project_id"], "window": consumer["window"], "state": "done",
                         "findings": touched})
    for finding in section.get("findings") or []:
        if isinstance(finding.get("other_side"), dict):
            finding["other_side"].pop("_escalated", None)
    return compared


def provider_checks(project_id: str, *, contracts: Any = None, registry: Any = None, ui_map_loader: Any = None,
                    test_loader: Any = None) -> Callable[[dict[str, Any]], None]:
    """A step for a provider's regression report: escalate its ``expectation_changed`` findings by what each
    consumer, in its window, does with the route (Failure clause 6: no consumer or no revision is a stated skip)."""

    def run(report: dict[str, Any]) -> None:
        nonlocal contracts, registry, ui_map_loader, test_loader
        section = report.get("test_changes") or {}
        if section.get("state") != "done":
            return
        if not any(f.get("signal") == "expectation_changed" for f in section.get("findings") or []):
            return
        if contracts is None:
            from api_contracts.store import default_store
            contracts = default_store()
        consumers = [p for p in partners(project_id, contracts) if p.role == "consumer"]
        cross = section.setdefault("cross_app", {}) or {}
        section["cross_app"] = cross
        if not consumers:
            cross["consumers"] = []
            cross["consumers_reason"] = skipped("No front end is linked to this project, so changed expectations "
                                                "were not compared with what a consumer reads.")["reason"]
            return
        if registry is None:
            from telemetry.registry import default_registry
            registry = default_registry()
        if ui_map_loader is None:
            from projects.frontend.service import ui_map_for_revision as ui_map_loader
        if test_loader is None:
            from testguard.service import test_cases_for as test_loader
        inputs, states = [], []
        for partner in consumers:
            window = consumer_window(partner.project_id, project_id, report.get("base_revision_id"),
                                     report.get("candidate_revision_id"), registry)
            if not window.get("candidate"):
                states.append({"project_id": partner.project_id, "window": window, "state": "skipped",
                               "reason": "The front end had no indexed revision when this revision was indexed."})
                continue
            try:
                inputs.append({"project_id": partner.project_id, "window": window,
                               "ui_map": ui_map_loader(partner.project_id, window["candidate"]),
                               "cases": test_loader(partner.project_id, window["candidate"]),
                               "base_cases": test_loader(partner.project_id, window["base"])
                               if window.get("base") and window["base"] != window["candidate"] else []})
            except Exception:  # noqa: BLE001 — one unreadable consumer does not stop the others
                states.append({"project_id": partner.project_id, "window": window, "state": "unavailable",
                               "reason": "The front end's revision could not be read."})
        cross["consumers"] = [*states, *escalate(report, consumers=inputs)]

    return run


# --- cross-app targets and tests to run (clauses 41-43) ----------------------------------------------------

def consumer_views(project_id: str, *, contracts: Any = None, registry: Any = None, ui_map_loader: Any = None,
                   test_loader: Any = None, notes: list[str] | None = None) -> list[dict[str, Any]]:
    """Each consumer of ``project_id`` at its newest ready revision: UI map, test cases and tests. A consumer that
    cannot be read is named in ``notes`` and left out."""
    if contracts is None:
        from api_contracts.store import default_store
        contracts = default_store()
    consumers = [p for p in partners(project_id, contracts) if p.role == "consumer"]
    if not consumers:
        return []
    if registry is None:
        from telemetry.registry import default_registry
        registry = default_registry()
    if ui_map_loader is None:
        from projects.frontend.service import ui_map_for_revision as ui_map_loader
    if test_loader is None:
        from testguard.service import test_records_for as test_loader
    views = []
    for partner in consumers:
        revision = newest_ready(partner.project_id, registry)
        if revision is None:
            if notes is not None:
                notes.append(f"Front end {partner.project_id} has no indexed revision, so its calls are left out.")
            continue
        try:
            ui_map = ui_map_loader(partner.project_id, revision["revision_id"]) or {}
        except Exception:  # noqa: BLE001 — the other consumers still count
            if notes is not None:
                notes.append(f"Front end {partner.project_id} could not be read, so its calls are left out.")
            continue
        try:
            cases, tests = test_loader(partner.project_id, revision["revision_id"])
        except Exception:  # noqa: BLE001 — calls and pages still count without its tests
            cases, tests = [], []
            if notes is not None:
                notes.append(f"The tests of front end {partner.project_id} could not be read.")
        views.append({"project_id": partner.project_id, "revision_id": revision["revision_id"],
                      "matched_by": partner.matched_by, "ui_map": ui_map, "cases": cases, "tests": tests})
    return views


def _sites(ui_map: dict[str, Any], method: str, path: str) -> list[dict[str, Any]]:
    method = method.upper()
    return [c for c in ui_map.get("http_calls") or [] if c.get("url")
            and (method in ("ANY", "*") or str(c.get("method") or "").upper() in (method, "*", ""))
            and path_matches(str(c["url"]), path)]


def route_usage(view: dict[str, Any], method: str, path: str) -> dict[str, Any] | None:
    """Clauses 41-42: the components and pages of one consumer that call a provider route, and the response
    fields it reads (traced reads, and the properties of the typed model the request names)."""
    from api_contracts.conformance import Reach

    ui_map = view.get("ui_map") or {}
    sites = _sites(ui_map, method, path)
    if not sites:
        return None
    seen = Reach(ui_map).of(sites)
    ids = {site.get("id") for site in sites}
    fields = {read["path"] for component in ui_map.get("components") or []
              for read in component.get("field_reads") or [] if read.get("call") in ids and read.get("path")}
    models = {model["name"]: model for model in ui_map.get("models") or []}
    typed = []
    for site in sites:
        model = models.get(str(site.get("response_type") or "").removesuffix("[]"))
        if model:
            typed.append(model["name"])
            fields |= {prop["name"] for prop in model.get("properties") or []}
    return {"project_id": view["project_id"], "revision_id": view.get("revision_id"),
            "components": [{"name": c["name"], "file": c["file"]} for c in seen["components"]][:20],
            "pages": seen["routes"][:20], "calls": seen["calls"][:20], "fields": sorted(fields)[:60],
            "models": sorted(set(typed))}


def consumer_tests_to_run(views: list[dict[str, Any]], routes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Clause 43: consumer tests that mock or call a changed operation, and tests of the pages that render the
    calling components."""
    from agent.plugins.languages.javascript.mocks import normalize_address
    from bootstrap.ranking import _tested

    rows = []
    for view in views:
        found: dict[str, set[str]] = {}
        ui_map = view.get("ui_map") or {}
        calls = ui_map.get("http_calls") or []
        for route in routes:
            method, path = str(route.get("method") or "ANY").upper(), str(route.get("path") or "")
            name = f"{method} {path}"
            for case, _mock in _mocks_for(view.get("cases") or [], method, path, calls):
                found.setdefault(case.file, set()).add(f"mocks {name}")
            usage = route_usage(view, method, path)
            if usage is None:
                continue
            calling = {call["file"] for call in usage["calls"]} | {c["file"] for c in usage["components"]}
            for test in view.get("tests") or []:
                if calling & set(test.references):
                    found.setdefault(test.file, set()).add(f"imports code that calls {name}")
            page_files = {r.get("path"): r.get("file") or "" for r in ui_map.get("routes") or []}
            for page in usage["pages"]:
                for file in _tested(normalize_address(page) or page, page_files.get(page, ""), view.get("tests") or []):
                    found.setdefault(file, set()).add(f"tests page {page}, which calls {name}")
        rows += [{"project_id": view["project_id"], "file": file, "why": sorted(why)}
                 for file, why in sorted(found.items())]
    return rows


__all__ = ["CONTRACT", "MATCHED_BY_PATH", "Partner", "body_shape", "consumer_window", "match_operation",
           "consumer_checks", "consumer_tests_to_run", "consumer_views", "escalate", "mock_address", "mock_drift", "old_fields", "newest_ready", "partners", "path_matches", "provider_checks", "route_usage", "recorded_responses", "skipped"]
