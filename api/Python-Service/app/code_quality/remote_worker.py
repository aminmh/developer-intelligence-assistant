"""The assessment's jobs on the analyzer worker: SonarQube, Psalm, ts-facts and the history secret scan."""
from __future__ import annotations

import base64
import hashlib
import io
import zipfile
from typing import Any
from uuid import uuid4

from analyzer_worker import client
from analyzer_worker.client import RemoteWorkerError

MAX_WORKER_FINDINGS = 500
_ALLOWED_ANALYZERS = {"sonarqube", "psalm", "ts-facts"}
_TS_FACTS_LANGUAGES = {"javascript", "typescript", "vue"}
_ALLOWED_STATUSES = {"complete", "partial", "failed", "unavailable", "disabled"}


def check_sonarqube_access(target: dict[str, Any], server_url: str,
                           project_key: str, token: str) -> dict[str, Any]:
    """Ask the pinned worker to check SonarQube read access without transferring source."""
    if not isinstance(token, str) or not token or len(token) > 8192:
        raise RemoteWorkerError("Save a valid SonarQube token before testing access.")
    response = client.request_worker(target, "POST", "/v1/sonarqube/check", {
        "schema_version": 1, "server_url": server_url,
        "project_key": project_key, "token": token,
    }, timeout=30)
    if (response.get("schema_version") != 1 or response.get("status") != "ready"
            or response.get("read_access") != "verified"
            or response.get("project_key") != project_key
            or not isinstance(response.get("server_version"), str)):
        raise RemoteWorkerError("The analyzer worker returned an invalid SonarQube access result.")
    return {"schema_version": 1, "status": "ready", "read_access": "verified",
            "project_key": project_key, "server_version": response["server_version"][:80]}


def list_sonarqube_issues(target: dict[str, Any], server_url: str,
                          project_key: str, token: str) -> dict[str, Any]:
    """Ask the pinned worker to read open SonarQube issues; no source is transferred."""
    if not isinstance(token, str) or not token or len(token) > 8192:
        raise RemoteWorkerError("Save a valid SonarQube token before reading findings.")
    response = client.request_worker(target, "POST", "/v1/sonarqube/issues", {
        "schema_version": 1, "server_url": server_url,
        "project_key": project_key, "token": token,
    }, timeout=45)
    issues = response.get("issues")
    if (response.get("schema_version") != 1 or response.get("status") != "ready"
            or response.get("project_key") != project_key or not isinstance(issues, list)
            or len(issues) > 500 or not isinstance(response.get("server_version"), str)
            or type(response.get("total")) is not int or not isinstance(response.get("truncated"), bool)
            or not all(isinstance(item, dict) for item in issues)):
        raise RemoteWorkerError("The analyzer worker returned an invalid SonarQube findings result.")
    return {"schema_version": 1, "status": "ready", "project_key": project_key,
            "server_version": response["server_version"][:80], "issues": issues,
            "total": response["total"], "truncated": response["truncated"]}


def _not_selected(name: str) -> dict[str, Any]:
    reason = {"psalm": "No PHP source to trace.",
              "ts-facts": "No JavaScript, TypeScript or Vue source, or the worker does not offer the API's "
                          "ts-facts version; it runs in the API."}.get(name, "The analyzer is disabled for this project.")
    return _unavailable(name, reason, "disabled")


def _ts_facts_on_worker(target: dict[str, Any]) -> bool:
    """ts-facts runs on the worker only at exactly the API's version (spec rules 14-15)."""
    from infra import ts_facts
    from producers.location import choose_location

    try:
        advertised = {"producers": client.get_worker_producers(target)}
    except (RemoteWorkerError, AttributeError):
        return False
    local = ts_facts.TS_FACTS_VERSION if ts_facts.installed() else None
    return choose_location(ts_facts.TS_FACTS_PRODUCER, local, advertised, worker_configured=True).ran_on == "worker"


def _archive_names(archive_data: bytes) -> list[str]:
    from infra.source_archive import safe_archive_path

    names = []
    try:
        with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
            for member in archive.infolist():
                try:
                    path = safe_archive_path(member.filename)
                except (ValueError, TypeError):
                    continue
                if path and not member.is_dir():
                    names.append(path)
    except (OSError, zipfile.BadZipFile):
        return []
    return names


def run_worker(target: dict[str, Any], settings: dict[str, Any], archive_data: bytes,
               files: list[str], languages: dict[str, int], revision_id: str,
               commit_sha: str | None, token: str | None,
               taint_stubs: dict[str, str] | None = None) -> dict[str, Any]:
    if not target.get("source_transfer_consent"):
        reason = "Explicit consent is required before transferring source to the configured analyzer worker."
        return {name: _unavailable(name, reason) for name in _ALLOWED_ANALYZERS}
    # SonarQube is opt-in per project; Psalm taint analysis is the bundled PHP baseline.
    enabled = {"sonarqube": bool(settings.get("sonarqube", {}).get("enabled")),
               "psalm": "php" in languages}
    if enabled["psalm"]:
        # A worker built before Psalm was added rejects the analyzer and would fail the whole job;
        # ask first and leave Psalm to the API fallback when the worker does not offer it.
        try:
            enabled["psalm"] = client.get_worker_capabilities(target).get("psalm", {}).get("status") == "ready"
        except (RemoteWorkerError, AttributeError):
            enabled["psalm"] = False
    enabled["ts-facts"] = bool(_TS_FACTS_LANGUAGES & set(languages)) and _ts_facts_on_worker(target)
    analyzers = [name for name in sorted(_ALLOWED_ANALYZERS) if enabled[name]]
    if not analyzers:
        return {name: _not_selected(name) for name in _ALLOWED_ANALYZERS}
    if "ts-facts" in analyzers:
        # ts-facts reads tsconfig/jsconfig (rule 12); the worker gets them so both locations see the same input.
        from infra.ts_facts import config_files

        files = sorted(set(files) | set(config_files(_archive_names(archive_data))))
    try:
        source_bundle, line_counts = client.source_bundle(archive_data, files)
    except RemoteWorkerError as exc:
        return {name: _unavailable(name, str(exc)) for name in analyzers} | {
            name: _not_selected(name) for name in _ALLOWED_ANALYZERS - set(analyzers)}
    bundle_sha256 = hashlib.sha256(source_bundle).hexdigest()
    payload = {
        "schema_version": 1,
        "job_id": str(uuid4()),
        "revision_id": revision_id,
        "commit_sha": commit_sha,
        "archive_base64": base64.b64encode(source_bundle).decode("ascii"),
        "bundle_sha256": bundle_sha256,
        "files": files,
        "file_line_counts": line_counts,
        "languages": languages,
        "analyzers": analyzers,
        "settings": {
            "sonarqube": {key: value for key, value in settings.get("sonarqube", {}).items()
                          if key in {"enabled", "server_url", "project_key", "source_upload_consent"}},
        },
        "sonarqube_token": token if "sonarqube" in analyzers else None,
    }
    if "psalm" in analyzers and taint_stubs:
        payload["taint_stubs"] = taint_stubs
    try:
        result = client.request_worker(target, "POST", "/v1/jobs", payload, timeout=450)
        if (result.get("schema_version") != 1 or result.get("job_id") != payload["job_id"]
                or result.get("revision_id") != revision_id or result.get("commit_sha") != commit_sha
                or result.get("bundle_sha256") != bundle_sha256):
            raise RemoteWorkerError("The analyzer worker returned a result for a different job.")
        outputs = result.get("analyzers")
        if not isinstance(outputs, dict) or set(outputs) != set(analyzers):
            raise RemoteWorkerError("The analyzer worker response is missing analyzer results.")
        normalized: dict[str, Any] = {}
        for name in _ALLOWED_ANALYZERS:
            output = outputs.get(name)
            if name not in analyzers:
                normalized[name] = _not_selected(name)
                continue
            normalized[name] = (_validate_ts_facts(output, set(files), line_counts) if name == "ts-facts"
                                else _validate_result(name, output, set(files), line_counts))
        return normalized
    except RemoteWorkerError as exc:
        return {name: _unavailable(name, str(exc)) for name in analyzers} | {
            name: _not_selected(name) for name in _ALLOWED_ANALYZERS - set(analyzers)}


def run_history_job(target: dict[str, Any], history: bytes, revision_id: str, commit_sha: str) -> dict[str, Any]:
    """Scan a revision's history artifact for committed secrets on the worker (plan task 12).

    Raises RemoteWorkerError when the worker cannot run it (no consent, an older worker without the
    scanner, transport errors); the caller then falls back to the API's own scanner.
    """
    from code_quality import history_secrets

    if not target.get("source_transfer_consent"):
        raise RemoteWorkerError("Explicit consent is required before transferring source to the analyzer worker.")
    capability = client.get_worker_capabilities(target).get("betterleaks")
    if not isinstance(capability, dict) or capability.get("status") != "ready":
        raise RemoteWorkerError("The analyzer worker does not offer the history secret scan.")
    digest = hashlib.sha256(history).hexdigest()
    payload = {"schema_version": 1, "job_id": str(uuid4()), "revision_id": revision_id, "commit_sha": commit_sha,
               "history_base64": base64.b64encode(history).decode("ascii"), "history_sha256": digest}
    result = client.request_worker(target, "POST", "/v1/history-scan", payload, timeout=history_secrets.TIMEOUT_SECONDS + 60)
    if (result.get("schema_version") != 1 or result.get("job_id") != payload["job_id"]
            or result.get("revision_id") != revision_id or result.get("commit_sha") != commit_sha
            or result.get("history_sha256") != digest):
        raise RemoteWorkerError("The analyzer worker returned a result for a different job.")
    try:
        return history_secrets.validate_result(result.get("result"))
    except ValueError as exc:
        raise RemoteWorkerError(str(exc)) from exc


def _unavailable(name: str, reason: str, status: str = "unavailable") -> dict[str, Any]:
    return {"name": name, "version": "unknown", "status": status, "findings": [],
            "scanned_files": 0, "skipped_files": 0, "reason": reason[:300]}


def _validate_trace(trace: Any, selected_files: set[str], line_counts: dict[str, int]) -> list[dict[str, Any]]:
    """A data-flow path: at most 16 steps, each inside the revision's files and lines."""
    if not isinstance(trace, list) or not 2 <= len(trace) <= 16:
        raise RemoteWorkerError("The analyzer worker returned a malformed data-flow trace.")
    steps = []
    for step in trace:
        if (not isinstance(step, dict) or step.get("file") not in selected_files or type(step.get("line")) is not int
                or not 1 <= step["line"] <= line_counts.get(step["file"], 0)
                or not isinstance(step.get("code"), str) or len(step["code"]) > 160):
            raise RemoteWorkerError("The analyzer worker returned a data-flow step outside the revision.")
        steps.append({"file": step["file"], "line": step["line"], "code": step["code"]})
    return steps


def _validate_result(name: str, value: Any, selected_files: set[str],
                     line_counts: dict[str, int]) -> dict[str, Any]:
    if not isinstance(value, dict) or value.get("name") != name or value.get("status") not in _ALLOWED_STATUSES:
        raise RemoteWorkerError("The analyzer worker returned a malformed analyzer result.")
    findings = value.get("findings", [])
    if not isinstance(findings, list) or len(findings) > MAX_WORKER_FINDINGS:
        raise RemoteWorkerError("The analyzer worker returned findings outside the configured limit.")
    safe_findings = []
    for finding in findings:
        if not isinstance(finding, dict):
            raise RemoteWorkerError("The analyzer worker returned a malformed finding.")
        path, line, message = finding.get("file"), finding.get("line"), finding.get("message")
        if (path not in selected_files or type(line) is not int or line < 1
                or line > line_counts.get(path, 0) or not isinstance(message, str)
                or not message.strip() or len(message) > 600
                or not isinstance(finding.get("rule"), str) or len(finding["rule"]) > 180
                or finding.get("category") not in {"security", "clean_code", "maintainability", "reliability", "performance"}
                or finding.get("tool") != name or not isinstance(finding.get("severity"), str)
                or len(finding["severity"]) > 24 or not isinstance(finding.get("version"), str)
                or len(finding["version"]) > 80):
            raise RemoteWorkerError("The analyzer worker returned an out-of-revision finding.")
        safe = {key: finding.get(key) for key in
                ("rule", "category", "severity", "file", "line", "message", "tool", "version")}
        if "trace" in finding:
            safe["trace"] = _validate_trace(finding["trace"], selected_files, line_counts)
        safe_findings.append(safe)
    result = {key: value.get(key) for key in
              ("name", "version", "status", "scanned_files", "skipped_files", "supported_languages",
               "unsupported_languages", "languages", "unresolved", "reason")}
    result["findings"] = safe_findings
    result["version"] = str(result.get("version") or "unknown")[:80]
    result["reason"] = str(result["reason"] or "")[:300] or None
    for list_key in ("supported_languages", "unsupported_languages", "languages", "unresolved"):
        values = result.get(list_key)
        if values is not None and (not isinstance(values, list) or len(values) > 100
                                   or any(not isinstance(item, str) or len(item) > 240 for item in values)):
            raise RemoteWorkerError("The analyzer worker returned invalid coverage details.")
    for count_key in ("scanned_files", "skipped_files"):
        count = result.get(count_key, 0)
        if type(count) is not int or count < 0 or count > len(selected_files):
            raise RemoteWorkerError("The analyzer worker returned invalid coverage counts.")
    return result


MAX_TS_FACTS_SITES = 200_000


def _validate_ts_facts(value: Any, selected_files: set[str], line_counts: dict[str, int]) -> dict[str, Any]:
    """A worker's ts-facts result: its call and input sites, each inside the sent revision."""
    from infra.ts_facts import MAX_SITES_PER_FILE, TS_FACTS_FACTS_SCHEMA

    if not isinstance(value, dict) or value.get("name") != "ts-facts" or value.get("status") not in _ALLOWED_STATUSES:
        raise RemoteWorkerError("The analyzer worker returned a malformed analyzer result.")
    result = {"name": "ts-facts", "version": str(value.get("version") or "unknown")[:80], "status": value["status"],
              "findings": [], "reason": str(value.get("reason") or "")[:300] or None}
    if value["status"] not in {"complete", "partial"}:
        return result
    facts = value.get("facts")
    if not isinstance(facts, dict) or facts.get("schema") != TS_FACTS_FACTS_SCHEMA or not isinstance(facts.get("files"), list):
        raise RemoteWorkerError("The analyzer worker returned malformed ts-facts output.")

    def text(item: Any, limit: int) -> str | None:
        if item is None:
            return None
        if not isinstance(item, str) or len(item) > limit:
            raise RemoteWorkerError("The analyzer worker returned an invalid ts-facts site.")
        return item

    clean_files, total = [], 0
    for entry in facts["files"]:
        if not isinstance(entry, dict) or entry.get("path") not in selected_files:
            raise RemoteWorkerError("The analyzer worker returned ts-facts outside the sent revision.")
        path = entry["path"]
        calls, inputs = entry.get("calls") or [], entry.get("inputs") or []
        if not isinstance(calls, list) or not isinstance(inputs, list) or len(calls) + len(inputs) > MAX_SITES_PER_FILE:
            raise RemoteWorkerError("The analyzer worker returned too many ts-facts sites.")
        total += len(calls) + len(inputs)
        if total > MAX_TS_FACTS_SITES:
            raise RemoteWorkerError("The analyzer worker returned too many ts-facts sites.")
        clean_calls, clean_inputs = [], []
        for site in [*calls, *inputs]:
            line = site.get("line") if isinstance(site, dict) else None
            if type(line) is not int or line < 1 or line > line_counts.get(path, 0):
                raise RemoteWorkerError("The analyzer worker returned a ts-facts site outside its file.")
        for call in calls:
            clean_calls.append({"kind": text(call.get("kind"), 40), "name": text(call.get("name"), 240),
                                "class": text(call.get("class"), 600), "receiver": text(call.get("receiver"), 240),
                                "receiver_type": text(call.get("receiver_type"), 600),
                                "symbol": text(call.get("symbol"), 600), "line": call["line"],
                                "scope": text(call.get("scope"), 600)})
        for item in inputs:
            clean_inputs.append({"kind": text(item.get("kind"), 40), "name": text(item.get("name"), 240),
                                 "line": item["line"], "scope": text(item.get("scope"), 600)})
        clean_files.append({"path": path, "calls": clean_calls, "inputs": clean_inputs})
    result["facts"] = {"schema": TS_FACTS_FACTS_SCHEMA, "language": "typescript", "files": clean_files}
    return result
