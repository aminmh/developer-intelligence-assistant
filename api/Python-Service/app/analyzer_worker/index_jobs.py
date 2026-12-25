"""SCIP and language-server indexing of a revision on the analyzer worker."""
from __future__ import annotations

import base64
import hashlib
import io
import os
import zipfile
from typing import Any
from uuid import uuid4

from analyzer_worker import client
from analyzer_worker.client import RemoteWorkerError

# --- SCIP (precise references for the symbol graph) -----------------------------------------------------

MAX_SCIP_RESPONSE_BYTES = 24 * 1024 * 1024
MAX_SCIP_DEFINITIONS = 20_000
MAX_SCIP_REFERENCES = 50_000
_SCIP_SUFFIXES = {".ts": "typescript", ".tsx": "typescript", ".js": "typescript", ".jsx": "typescript",
                  ".mjs": "typescript", ".cjs": "typescript", ".py": "python"}
_SCIP_DEFINITION_KINDS = {"class", "method", "function"}
_SCIP_REFERENCE_KINDS = {"method_call", "function_call", "class_reference"}


def scip_inventory(archive_data: bytes) -> tuple[list[str], dict[str, int]]:
    """TypeScript/JavaScript and Python source files of a revision archive, and counts per language."""
    from infra.source_archive import MAX_FILE_BYTES, is_excluded_source_path, safe_archive_path

    files: list[str] = []
    languages: dict[str, int] = {}
    with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
        for member in sorted(archive.infolist(), key=lambda item: item.filename):
            try:
                path = safe_archive_path(member.filename)
            except (ValueError, TypeError):
                continue
            suffix = os.path.splitext(path)[1].lower()
            language = _SCIP_SUFFIXES.get(suffix)
            if (language is None or member.is_dir() or member.file_size > MAX_FILE_BYTES
                    or path.endswith(".d.ts") or is_excluded_source_path(path)):
                continue
            files.append(path)
            languages[language] = languages.get(language, 0) + 1
    return files, languages


def _scip_record(record: Any, files: set[str], fields: dict[str, type], kinds: set[str]) -> dict[str, Any] | None:
    """One worker record, keeping only known fields of the right type; None when it is unusable."""
    if not isinstance(record, dict) or record.get("kind") not in kinds or record.get("file") not in files:
        return None
    clean: dict[str, Any] = {}
    for name, kind in fields.items():
        value = record.get(name)
        if value is None:
            continue
        if not isinstance(value, kind) or (isinstance(value, str) and len(value) > 500):
            return None
        clean[name] = value
    clean["origin"] = "scip"
    return clean


def run_scip_job(target: dict[str, Any], archive_data: bytes, files: list[str], languages: dict[str, int],
                 revision_id: str, commit_sha: str | None) -> dict[str, Any]:
    """Index a revision's TS/JS and Python with SCIP on the worker; returns a validated symbol export."""
    if not target.get("source_transfer_consent"):
        raise RemoteWorkerError("Explicit consent is required before transferring source to the analyzer worker.")
    source_bundle, line_counts = client.source_bundle(archive_data, files)
    bundle_sha256 = hashlib.sha256(source_bundle).hexdigest()
    payload = {
        "schema_version": 1, "job_id": str(uuid4()), "revision_id": revision_id, "commit_sha": commit_sha,
        "archive_base64": base64.b64encode(source_bundle).decode("ascii"), "bundle_sha256": bundle_sha256,
        "files": files, "file_line_counts": line_counts, "languages": languages, "analyzers": ["scip"],
        "settings": {"sonarqube": {"enabled": False}}, "sonarqube_token": None,
    }
    result = client.request_worker(target, "POST", "/v1/jobs", payload, timeout=450, max_bytes=MAX_SCIP_RESPONSE_BYTES)
    if (result.get("job_id") != payload["job_id"] or result.get("revision_id") != revision_id
            or result.get("bundle_sha256") != bundle_sha256):
        raise RemoteWorkerError("The analyzer worker returned a result for a different job.")
    output = (result.get("analyzers") or {}).get("scip")
    if not isinstance(output, dict) or not isinstance(output.get("definitions"), list) \
            or not isinstance(output.get("references"), list):
        raise RemoteWorkerError("The analyzer worker returned no SCIP result.")
    selected = set(files)
    definitions = [d for d in (
        _scip_record(r, selected, {"kind": str, "fqn": str, "name": str, "owner": str, "file": str,
                                   "line": int, "end_line": int}, _SCIP_DEFINITION_KINDS)
        for r in output["definitions"][:MAX_SCIP_DEFINITIONS]) if d and d.get("fqn")]
    references = [r for r in (
        _scip_record(r, selected, {"scope": str, "kind": str, "to_fqn": str, "to_member": str, "file": str,
                                   "line": int}, _SCIP_REFERENCE_KINDS)
        for r in output["references"][:MAX_SCIP_REFERENCES]) if r and r.get("scope") and r.get("to_fqn")]
    coverage = output.get("languages") if isinstance(output.get("languages"), dict) else {}
    return {"definitions": definitions, "references": references,
            "languages": {str(k)[:40]: {"status": str((v or {}).get("status"))[:20],
                                        **({"reason": str(v["reason"])[:300]} if isinstance(v, dict) and v.get("reason") else {})}
                          for k, v in list(coverage.items())[:8]},
            "truncated": bool(output.get("truncated")) or len(output["definitions"]) > MAX_SCIP_DEFINITIONS
            or len(output["references"]) > MAX_SCIP_REFERENCES}


# --- LSP indexer (language servers feed the symbol graph) ------------------------------------------------

MAX_LSP_RESPONSE_BYTES = 32 * 1024 * 1024
MAX_LSP_DEFINITIONS = 20_000
MAX_LSP_REFERENCES = 50_000
MAX_LSP_RELATIONS = 50
_LSP_DEFINITION_KINDS = {"class", "interface", "trait", "enum", "method", "property", "class_const", "function",
                         "const"}
_LSP_REFERENCE_KINDS = {"method_call", "function_call", "class_reference", "class_const", "property_fetch", "new"}
_LSP_RELATION_KINDS = {"extends", "implements", "uses_trait"}


def lsp_inventory(archive_data: bytes, extensions: dict[str, list[str]]) -> tuple[list[str], dict[str, int]]:
    """Source files of a revision archive for the LSP-indexed languages, and counts per language."""
    from infra.source_archive import MAX_FILE_BYTES, is_excluded_source_path, safe_archive_path

    by_suffix = {suffix: language for language, suffixes in extensions.items() for suffix in suffixes}
    files: list[str] = []
    languages: dict[str, int] = {}
    with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
        for member in sorted(archive.infolist(), key=lambda item: item.filename):
            try:
                path = safe_archive_path(member.filename)
            except (ValueError, TypeError):
                continue
            language = by_suffix.get(os.path.splitext(path)[1].lower())
            if language is None or member.is_dir() or member.file_size > MAX_FILE_BYTES or is_excluded_source_path(path):
                continue
            files.append(path)
            languages[language] = languages.get(language, 0) + 1
    return files, languages


def _lsp_definition(record: Any, files: set[str]) -> dict[str, Any] | None:
    clean = _scip_record(record, files, {"kind": str, "fqn": str, "name": str, "owner": str, "file": str,
                                         "line": int, "end_line": int}, _LSP_DEFINITION_KINDS)
    if clean is None or not clean.get("fqn"):
        return None
    clean["origin"] = "lsp"
    relations = record.get("relations")
    if relations is not None:
        if (not isinstance(relations, list) or len(relations) > MAX_LSP_RELATIONS
                or any(not isinstance(r, dict) or r.get("kind") not in _LSP_RELATION_KINDS
                       or not isinstance(r.get("target"), str) or len(r["target"]) > 500 for r in relations)):
            return None
        clean["relations"] = [{"kind": r["kind"], "target": r["target"]} for r in relations]
    return clean


def run_lsp_job(target: dict[str, Any], archive_data: bytes, files: list[str], languages: dict[str, int],
                revision_id: str, commit_sha: str | None,
                previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Index a revision with language servers on the worker; returns a validated symbol export.

    ``previous`` is the stored per-language reuse state the worker builds on; the state the worker
    returns is checked like the rest of its output before it is stored (clauses 37c-37d).
    """
    if not target.get("source_transfer_consent"):
        raise RemoteWorkerError("Explicit consent is required before transferring source to the analyzer worker.")
    source_bundle, line_counts = client.source_bundle(archive_data, files)
    bundle_sha256 = hashlib.sha256(source_bundle).hexdigest()
    payload = {
        "schema_version": 1, "job_id": str(uuid4()), "revision_id": revision_id, "commit_sha": commit_sha,
        "archive_base64": base64.b64encode(source_bundle).decode("ascii"), "bundle_sha256": bundle_sha256,
        "files": files, "file_line_counts": line_counts, "languages": languages, "analyzers": ["lsp"],
        "settings": {"sonarqube": {"enabled": False}}, "sonarqube_token": None,
    }
    if previous:
        payload["lsp_previous"] = previous
    # The worker's own run limit is 900 s (config/lsps.yml); allow transfer on top.
    result = client.request_worker(target, "POST", "/v1/jobs", payload, timeout=960, max_bytes=MAX_LSP_RESPONSE_BYTES)
    if (result.get("job_id") != payload["job_id"] or result.get("revision_id") != revision_id
            or result.get("bundle_sha256") != bundle_sha256):
        raise RemoteWorkerError("The analyzer worker returned a result for a different job.")
    output = (result.get("analyzers") or {}).get("lsp")
    if not isinstance(output, dict) or not isinstance(output.get("definitions"), list) \
            or not isinstance(output.get("references"), list):
        raise RemoteWorkerError("The analyzer worker returned no LSP result.")
    selected = set(files)
    definitions = [d for d in (_lsp_definition(r, selected) for r in output["definitions"][:MAX_LSP_DEFINITIONS]) if d]
    references = []
    for record in output["references"][:MAX_LSP_REFERENCES]:
        clean = _scip_record(record, selected, {"scope": str, "kind": str, "to_fqn": str, "to_member": str,
                                                "file": str, "line": int}, _LSP_REFERENCE_KINDS)
        if clean and clean.get("scope") and clean.get("to_fqn"):
            clean["origin"] = "lsp"
            references.append(clean)
    coverage = output.get("languages") if isinstance(output.get("languages"), dict) else {}
    languages_out = {str(k)[:40]: {"status": str((v or {}).get("status"))[:20],
                                   **({"reason": str(v["reason"])[:300]} if isinstance(v, dict) and v.get("reason") else {})}
                     for k, v in list(coverage.items())[:8]}
    truncated = (bool(output.get("truncated")) or len(output["definitions"]) > MAX_LSP_DEFINITIONS
                 or len(output["references"]) > MAX_LSP_REFERENCES)
    from lsp.jobs import overall_status

    status = overall_status(languages_out)
    if status == "complete" and truncated:
        status = "partial"
    from lsp.export_store import clean_reuse_state

    reuse = {}
    raw_reuse = output.get("reuse") if isinstance(output.get("reuse"), dict) else {}
    for language, state in list(raw_reuse.items())[:8]:
        clean = clean_reuse_state(state, selected) if language in languages_out else None
        if clean is not None:
            reuse[language] = clean
    return {"name": "lsp", "origin": "lsp", "status": status, "languages": languages_out,
            "definitions": definitions, "references": references, "truncated": truncated, "reuse": reuse}
