"""Agent change verification (@.archcore/regression/agent-change-verification.spec.md).

A coding agent asks DIA to judge its change: a candidate revision (a commit or a working tree)
compared with its base, against the agent's declared intent. A verification stores only its inputs.
Its verdict is computed on every read from the regression check report, with the release gate's
finding rules (``regression.findings.findings_from_report`` and ``checks_for``), so DIA judges an agent's
change exactly as it judges a release, and the same inputs always give the same verdict.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from regression.roles import production_symbols
from regression import service as _service
from regression.service import RegressionRequestError, RegressionUnavailable, default_base, resolve_pair, start_static
from regression.store import RegressionStore

PASS, ATTENTION, BLOCK, INCOMPLETE = "pass", "attention", "block", "incomplete"
CONTRACT_EXPECTATIONS = ("none", "additive", "breaking")
MAX_INTENT_ITEMS = 200
MAX_FINDINGS = 100
MAX_LISTED = 200


# --- intent (clauses 9-11) ------------------------------------------------------------------------

def normalize_intent(raw: Any) -> dict[str, Any]:
    """The declared intent, validated; an empty intent is allowed and checks nothing."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise RegressionRequestError("intent must be an object.")
    unknown = set(raw) - {"summary", "paths", "symbols", "contract", "prediction_id"}
    if unknown:
        raise RegressionRequestError(f"Unknown intent fields: {', '.join(sorted(unknown))}.")
    intent: dict[str, Any] = {}
    summary = raw.get("summary")
    if summary is not None:
        if not isinstance(summary, str):
            raise RegressionRequestError("intent.summary must be text.")
        intent["summary"] = summary.strip()[:500]
    for key in ("paths", "symbols"):
        values = raw.get(key)
        if values is None:
            continue
        if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
            raise RegressionRequestError(f"intent.{key} must be a list of non-empty strings.")
        if len(values) > MAX_INTENT_ITEMS:
            raise RegressionRequestError(f"intent.{key} may name at most {MAX_INTENT_ITEMS} items.")
        intent[key] = sorted({v.strip().lstrip("./") if key == "paths" else v.strip().lstrip("\\") for v in values})
    contract = raw.get("contract")
    if contract is not None:
        if contract not in CONTRACT_EXPECTATIONS:
            raise RegressionRequestError(f"intent.contract must be one of {', '.join(CONTRACT_EXPECTATIONS)}.")
        intent["contract"] = contract
    prediction = raw.get("prediction_id")
    if prediction is not None:
        if not isinstance(prediction, str) or not prediction:
            raise RegressionRequestError("intent.prediction_id must be text.")
        intent["prediction_id"] = prediction
    return intent


def _inside(path: str, fqn: str, intent: dict[str, Any]) -> bool:
    for prefix in intent.get("paths") or []:
        if path == prefix or path.startswith(prefix.rstrip("/") + "/"):
            return True
    return fqn.lstrip("\\") in set(intent.get("symbols") or [])


def outside_intent(report: dict[str, Any], intent: dict[str, Any]) -> list[dict[str, Any]]:
    """Clause 9: changed production code the intent's paths and symbols do not name."""
    if not intent.get("paths") and not intent.get("symbols"):
        return []
    return [{"fqn": row.get("fqn"), "path": row.get("path"), "line": row.get("line"), "change": row.get("change")}
            for row in production_symbols(report)
            if not _inside(row.get("path") or "", row.get("fqn") or "", intent)]


def intent_findings(report: dict[str, Any], intent: dict[str, Any], outside: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Clauses 10-11, plus an advisory note for clause 9: where the change departs from its intent."""
    from regression.findings import ADVISORY, BLOCKS, new_finding

    check_id = str(report.get("check_id") or "")
    found = []
    changes = report.get("contract_changes") or []
    expected = intent.get("contract")
    if expected == "none" and changes:
        departing = changes
    elif expected == "additive":
        departing = [c for c in changes if c.get("severity") == "breaking"]
    else:
        departing = []
    if departing:
        keys = sorted("|".join(str(c.get(k) or "") for k in ("source_id", "code", "operation", "pointer")) for c in departing)
        found.append(new_finding(
            check_id, "intent", f"contract:{expected}:" + ",".join(keys), severity="blocker", confidence="confirmed",
            effect=BLOCKS, summary=(f"The intent declares contract '{expected}', but the change makes "
                                    f"{len(departing)} contract change(s) it rules out."),
            evidence=[{"type": "contract_diff", **{k: c.get(k) for k in ("source_id", "code", "operation", "pointer",
                                                                         "severity", "message")}}
                      for c in departing[:10]]))
    if outside:
        found.append(new_finding(
            check_id, "intent", "outside:" + ",".join(sorted(str(o["fqn"]) for o in outside)), severity="low",
            confidence="confirmed", effect=ADVISORY,
            summary=f"{len(outside)} changed production symbol(s) lie outside the declared intent.",
            evidence=[{"type": "outside_intent", **o} for o in outside[:10]]))
    return found


# --- verdict (clauses 5-8, 19, F3, F5) ------------------------------------------------------------

def _superseded(project_id: str, revision_id: str, registry: Any) -> bool:
    try:
        return (registry or _service._registry()).get_by_revision_id(project_id, revision_id) is None
    except Exception:  # noqa: BLE001 — the registry being unreadable is not evidence of supersession
        return False


def _tests(report: dict[str, Any], uploaded: dict[str, Any] | None) -> dict[str, Any]:
    """Clauses 13 and 16: the tests that reach changed code, and the latest uploaded results."""
    from regression.junit import summarize

    to_run = [{key: row.get(key) for key in ("fqn", "path", "line")} for row in report.get("tests") or []]
    if not uploaded:
        return {"state": "not_run", "to_run": [{**t, "status": "missing"} for t in to_run[:MAX_LISTED]],
                "to_run_total": len(to_run), "results": None}
    summary = summarize(uploaded.get("cases") or [], to_run)
    state = "failed" if summary["counts"]["failed"] else "passed"
    return {"state": state, "to_run": summary["to_run"], "to_run_total": len(to_run),
            "results": {"counts": summary["counts"], "failing": summary["failing"], "uploaded_by": uploaded.get("uploaded_by"),
                        "uploaded_at": uploaded.get("uploaded_at"), "candidate": uploaded.get("candidate")}}


def evidence_findings(check_id: str, tests: dict[str, Any], untouched: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Clause 15 and clause 12: failing uploaded tests, and predicted dependents nobody checked."""
    from regression.findings import ADVISORY, BLOCKS, NEEDS_ACCEPTANCE, new_finding

    found = []
    for case in (tests.get("results") or {}).get("failing") or []:
        covers = case.get("covers_changed_code")
        found.append(new_finding(
            check_id, "tests", f"{case.get('class')}::{case.get('name')}", severity="high" if covers else "medium",
            confidence="confirmed", effect=BLOCKS if covers else NEEDS_ACCEPTANCE,
            summary=(f"Uploaded test {case.get('class')}::{case.get('name')} fails"
                     + (" and covers changed code." if covers else ".")),
            evidence=[{"type": "test_result", **{k: case.get(k) for k in ("class", "name", "file", "message")}}]))
    if untouched:
        found.append(new_finding(
            check_id, "prediction", "untouched:" + ",".join(sorted(u["fqn"] for u in untouched)), severity="low",
            confidence="probable", effect=ADVISORY,
            summary=f"{len(untouched)} predicted dependent(s) were neither changed nor reached by a test; check them.",
            evidence=[{"type": "predicted_untouched", **u} for u in untouched[:10]]))
    return found


def view(verification: dict[str, Any], check: dict[str, Any], registry: Any = None, *,
         uploaded: dict[str, Any] | None = None, prediction: dict[str, Any] | None = None) -> dict[str, Any]:
    """What a client reads: the verdict, its reasons and the evidence behind it."""
    from regression.findings import (
        BLOCKS, EFFECTS, NEEDS_ACCEPTANCE, SEVERITIES, UNAVAILABLE, checks_for, findings_from_report,
    )

    project_id = verification["project_id"]
    intent = verification.get("intent") or {}
    base = {key: verification[key] for key in ("verification_id", "project_id", "check_id", "base_revision_id",
                                                "candidate_revision_id", "created_at")}
    reasons: list[str] = []
    if _superseded(project_id, verification["candidate_revision_id"], registry):
        reasons.append("candidate_superseded")
    state = check.get("state")
    tests = {"state": "not_run", "to_run": [], "to_run_total": 0, "results": None}
    if intent.get("prediction_id") and prediction is None:
        reasons.append("prediction_unknown")
    if state != "done" or not check.get("report"):
        why = "check_failed" if state == "failed" else "check_running"
        return {**base, "state": state, "verdict": INCOMPLETE, "reasons": [why, *reasons],
                "error": check.get("error"), "intent": intent, "findings": [], "findings_total": 0, "checks": [],
                "scope": {"outside_intent": [], "predicted_untouched": []}, "tests": tests, "provenance": None}

    report = check["report"]
    outside = outside_intent(report, intent)
    tests = _tests(report, uploaded)
    from regression.predictions import predicted_untouched

    untouched = predicted_untouched(prediction, report) if prediction else []
    findings = [*findings_from_report(report), *intent_findings(report, intent, outside),
                *evidence_findings(str(report.get("check_id") or ""), tests, untouched)]
    findings = list({f["finding_id"]: f for f in findings}.values())
    findings.sort(key=lambda f: (EFFECTS.index(f["effect"]), SEVERITIES.index(f["severity"]), f["category"],
                                 f["summary"], f["finding_id"]))
    # The gate calls its weakened-test check "tests"; here that name belongs to the uploaded test results.
    checks = [{**row, "name": "test_changes"} if row["name"] == "tests" else row for row in checks_for(report, findings)]
    status = {row["name"]: row["status"] for row in checks}

    if any(f["effect"] == BLOCKS for f in findings):
        verdict = BLOCK
        reasons.insert(0, "blocking_findings")
    elif report.get("coverage") == "unavailable":
        verdict = INCOMPLETE
        reasons.insert(0, "impact_unavailable")
    elif status.get("static_rules") == UNAVAILABLE:
        verdict = INCOMPLETE
        reasons.insert(0, "static_rules_unavailable")
    elif any(f["effect"] == NEEDS_ACCEPTANCE for f in findings):
        verdict = ATTENTION
        reasons.insert(0, "needs_attention")
    else:
        verdict = PASS
        reasons.insert(0, "no_blocking_findings")
    # Clause 8: a pass still names everything that was not verified.
    unverified = [row for row in checks if row["status"] != "passed"]
    if tests["state"] == "not_run":  # never shown as passed (clause 16)
        unverified.append({"name": "tests", "status": "not_run", "reason": "No test results were uploaded."})
    return {**base, "state": state, "verdict": verdict, "reasons": reasons, "error": None, "intent": intent,
            "findings": findings[:MAX_FINDINGS], "findings_total": len(findings), "checks": checks,
            "unverified": unverified, "scope": {"outside_intent": outside[:MAX_LISTED], "predicted_untouched": untouched[:MAX_LISTED]},
            "tests": tests, "provenance": report.get("provenance")}


# --- create and read (clauses 1-4, F1-F2) ---------------------------------------------------------

WORKING_TREE = "working_tree"
_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def resolve_candidate(project_id: Any, candidate: Any, registry: Any) -> Any:
    """A revision id, or a shortcut an agent knows: ``working_tree`` (the newest ready working tree)
    or a commit SHA (that commit's indexed revision)."""
    if candidate == WORKING_TREE:
        row = registry.latest_ready(project_id, ("working_tree",)) if isinstance(project_id, str) and project_id else None
        if not row:
            raise RegressionUnavailable("no_working_tree: no ready working tree is synced for this project; "
                                        "start working-tree sync in the desktop helper.")
        return row["revision_id"]
    if isinstance(candidate, str) and _SHA.fullmatch(candidate):
        row = registry.get(project_id, candidate)
        if not row or row.get("state") != "ready" or not row.get("revision_id"):
            raise RegressionUnavailable(f"candidate_not_indexed: commit {candidate[:12]} has no ready revision.")
        return row["revision_id"]
    return candidate


def create(project_id: Any, candidate_revision_id: Any, *, base_revision_id: Any = None, intent: Any = None,
           created_by: str | None = None, store: RegressionStore | None = None, registry: Any = None,
           start: Callable[..., dict[str, Any]] = start_static) -> dict[str, Any]:
    """Start (or reuse) the check for a candidate and record a verification of it."""
    intent = normalize_intent(intent)
    store = store or RegressionStore()
    registry = registry or _service._registry()
    candidate_revision_id = resolve_candidate(project_id, candidate_revision_id, registry)
    if base_revision_id is None:
        base_revision_id = default_base(project_id, candidate_revision_id, registry)
    resolve_pair(project_id, base_revision_id, candidate_revision_id, registry)  # F1: before any graph read
    check = store.find_pair(project_id, base_revision_id, candidate_revision_id)  # clause 3
    if check is None:
        check = start(project_id, base_revision_id, candidate_revision_id, created_by=created_by, store=store)
    row = store.create_verification(project_id, check["check_id"], base_revision_id, candidate_revision_id,
                                    intent, created_by)
    return _view(store, row, registry)


def _view(store: RegressionStore, row: dict[str, Any], registry: Any) -> dict[str, Any]:
    project_id = row["project_id"]
    prediction_id = (row.get("intent") or {}).get("prediction_id")
    return view(row, store.get(project_id, row["check_id"]), registry,
                uploaded=store.latest_test_results(project_id, row["verification_id"]),
                prediction=store.get_prediction(project_id, prediction_id) if prediction_id else None)


def read(project_id: str, verification_id: str, *, store: RegressionStore | None = None,
         registry: Any = None) -> dict[str, Any]:
    store = store or RegressionStore()
    return _view(store, store.get_verification(project_id, verification_id), registry)


def add_test_results(project_id: str, verification_id: str, junit_xml: Any, *, uploaded_by: str | None = None,
                     store: RegressionStore | None = None, registry: Any = None) -> dict[str, Any]:
    """Clause 14, F4: bind uploaded JUnit results to this verification's candidate, uploader and time."""
    from regression.junit import JUnitError, parse_junit
    from regression.provenance import revision_side

    if not isinstance(junit_xml, str) or not junit_xml.strip():
        raise RegressionRequestError("junit_xml is required.")
    try:
        cases = parse_junit(junit_xml)
    except JUnitError as exc:
        raise RegressionRequestError(str(exc)) from exc
    store = store or RegressionStore()
    row = store.get_verification(project_id, verification_id)
    report = store.get(project_id, row["check_id"]).get("report") or {}
    candidate = (report.get("provenance") or {}).get("candidate")
    if not candidate:
        try:
            candidate = revision_side(project_id, (registry or _service._registry()).get_by_revision_id(
                project_id, row["candidate_revision_id"]))
        except Exception:  # noqa: BLE001 — the binding then names the revision only
            candidate = {"revision_id": row["candidate_revision_id"]}
    store.add_test_results(project_id, verification_id, candidate, {"cases": cases}, uploaded_by)
    return _view(store, row, registry)


def create_prediction(project_id: Any, revision: Any = None, *, symbols: Any = None, paths: Any = None,
                      created_by: str | None = None, store: RegressionStore | None = None, registry: Any = None,
                      predict: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """Clause 12: predict a planned change's impact on a revision (default: the newest ready one)."""
    from regression.predictions import predict as default_predict

    if not isinstance(project_id, str) or not project_id:
        raise RegressionRequestError("project_id is required.")
    store = store or RegressionStore()
    registry = registry or _service._registry()
    if revision in (None, ""):
        row = registry.latest_ready(project_id)
        if not row:
            raise RegressionUnavailable("This project has no indexed revision yet.")
        revision = row["revision_id"]
    revision = resolve_candidate(project_id, revision, registry)
    row = registry.get_by_revision_id(project_id, revision)
    if not row or row.get("state") != "ready":
        raise RegressionUnavailable(f"The revision {revision} is not ready.")
    prediction = (predict or default_predict)(project_id, revision, symbols=symbols, paths=paths)
    return store.create_prediction(project_id, revision, prediction, created_by)


__all__ = ["create", "read", "view", "add_test_results", "create_prediction", "normalize_intent", "outside_intent", "intent_findings",
           "RegressionRequestError", "RegressionUnavailable", "PASS", "ATTENTION", "BLOCK", "INCOMPLETE"]
