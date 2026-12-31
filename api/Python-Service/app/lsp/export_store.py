"""Stored LSP exports: what each run found and which definitions it covered, for the next run to reuse.

One JSON file per source archive checksum under ``LSP_EXPORT_DIR`` (default ``/app/data/lsp_exports``),
like the repo map. Per language it keeps the content hash of every source file, the definitions whose
references were queried or reused, those that timed out and wait, and the references with the definition each one points at,
and the server that answered when it was not the language's own one
(external-analyzer spec clauses 37c-37d; decision in
@.archcore/agent-tools/lsp-indexing-reuses-unchanged-files-and-runs-servers-in-parallel.adr.md).
The file goes when the last revision with that archive is removed (revision-removal clause 7).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple

EXPORT_VERSION = 2          # 2: calls outside functions are kept, with the file as their caller
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def export_dir() -> Path:
    return Path(os.environ.get("LSP_EXPORT_DIR", "/app/data/lsp_exports"))


def _valid(archive_sha256: Optional[str]) -> bool:
    return bool(archive_sha256) and bool(_SHA256.match(str(archive_sha256)))


def reuse_state(export: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """The per-language reuse state an ``index_directory`` export carries, ready to store."""
    found = {}
    for language, state in (export.get("reuse") or {}).items():
        if isinstance(state, dict) and isinstance(state.get("files"), dict):
            found[language] = {"status": (export.get("languages") or {}).get(language, {}).get("status"),
                               "files": state["files"], "queried": list(state.get("queried") or []),
                               "slow": list(state.get("slow") or []),
                               "references": list(state.get("references") or [])}
            if state.get("server"):
                found[language]["server"] = state["server"]
    return found


MAX_REUSE_FILES = 100_000
MAX_REUSE_QUERIED = 100_000
MAX_REUSE_REFERENCES = 50_000
_REFERENCE_KINDS = {"method_call", "function_call", "class_reference", "class_const", "property_fetch", "new"}


def clean_reuse_state(state: Any, selected: Optional[Set[str]] = None) -> Optional[Dict[str, Any]]:
    """One language's reuse state checked as untrusted input; None when its shape is wrong.

    Used on both sides of the analyzer worker. Entries of the wrong type, and with ``selected``
    files and references outside those files, are dropped; the rest is capped.
    """
    if not isinstance(state, dict) or not isinstance(state.get("files"), dict):
        return None
    queried, slow, references = (state.get(name) or [] for name in ("queried", "slow", "references"))
    if not all(isinstance(value, list) for value in (queried, slow, references)):
        return None
    files = {}
    for path, digest in list(state["files"].items())[:MAX_REUSE_FILES]:
        if (isinstance(path, str) and 0 < len(path) <= 1024 and isinstance(digest, str) and _SHA256.match(digest)
                and (selected is None or path in selected)):
            files[path] = digest
    kept_queried, kept_slow = ([k for k in keys[:MAX_REUSE_QUERIED] if isinstance(k, str) and 0 < len(k) <= 600]
                               for keys in (queried, slow))
    kept_references = []
    for record in references[:MAX_REUSE_REFERENCES]:
        if not isinstance(record, dict) or record.get("kind") not in _REFERENCE_KINDS:
            continue
        clean = {}
        for name, kind in (("scope", str), ("kind", str), ("to_fqn", str), ("to_member", str), ("file", str),
                           ("line", int), ("target", str)):
            value = record.get(name)
            if value is None and name == "to_member":
                clean[name] = None
                continue
            if not isinstance(value, kind) or isinstance(value, bool) or (isinstance(value, str) and len(value) > 600):
                clean = None
                break
            clean[name] = value
        if clean is None or (selected is not None and clean["file"] not in selected):
            continue
        clean["origin"] = "lsp"
        kept_references.append(clean)
    kept = {"files": files, "queried": kept_queried, "slow": kept_slow, "references": kept_references}
    if isinstance(state.get("server"), str) and 0 < len(state["server"]) <= 60:
        kept["server"] = state["server"]
    return kept


def clean_reuse_states(states: Any, selected: Optional[Set[str]] = None) -> Optional[Dict[str, Dict[str, Any]]]:
    """Per-language reuse states (at most 8 languages); None when any is malformed."""
    if not isinstance(states, dict) or len(states) > 8:
        return None
    found = {}
    for language, state in states.items():
        clean = clean_reuse_state(state, selected)
        if not isinstance(language, str) or len(language) > 40 or clean is None:
            return None
        found[language] = clean
    return found


def store_export(archive_sha256: Optional[str], identity: Dict[str, Any], export: Dict[str, Any], *,
                 latest: bool = True) -> bool:
    """Persist a run's reuse state; skips revisions without a verified archive or exports without one.

    Languages stored earlier for this archive stay. The project's next revision builds on the ``latest`` export."""
    languages = reuse_state(export)
    if not _valid(archive_sha256) or not identity.get("project_id") or not languages:
        return False
    stored = load_export(archive_sha256)
    if stored and stored.get("project_id") == str(identity["project_id"]):
        languages = {**(stored.get("languages") or {}), **languages}
    record = {"version": EXPORT_VERSION, "project_id": str(identity["project_id"]),
              "revision_id": identity.get("revision_id"), "commit_sha": identity.get("commit_sha"),
              "stored_at": time.time(), "languages": languages}
    directory = export_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{archive_sha256}.json"
    staging = target.with_suffix(".tmp")
    staging.write_text(json.dumps(record), encoding="utf-8")
    os.replace(staging, target)
    pointer = _latest_path(str(identity["project_id"]))
    if latest or not pointer.exists():
        staging = pointer.with_suffix(".tmp")
        staging.write_text(json.dumps({"archive_sha256": archive_sha256}), encoding="utf-8")
        os.replace(staging, pointer)
    return True


def _latest_path(project_id: str) -> Path:
    """Pointer to a project's most recently stored export (project ids are hashed into file names)."""
    return export_dir() / f"latest-{hashlib.sha256(project_id.encode('utf-8')).hexdigest()[:32]}.ptr"


def load_export(archive_sha256: Optional[str]) -> Optional[Dict[str, Any]]:
    if not _valid(archive_sha256):
        return None
    try:
        data = json.loads((export_dir() / f"{archive_sha256}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("version") == EXPORT_VERSION else None


def remove_export(archive_sha256: Optional[str]) -> bool:
    """Delete a stored export (after the last revision with that archive is removed)."""
    if not _valid(archive_sha256):
        return False
    try:
        (export_dir() / f"{archive_sha256}.json").unlink()
    except FileNotFoundError:
        return False
    return True


def previous_export(project_id: Optional[str], archive_sha256: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The export to build on: this archive's own when stored, else the project's most recent one."""
    if not project_id:
        return None
    own = load_export(archive_sha256)
    if own and own.get("project_id") == project_id:
        return own
    try:
        pointer = json.loads(_latest_path(project_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    latest = load_export(pointer.get("archive_sha256") if isinstance(pointer, dict) else None)
    return latest if latest and latest.get("project_id") == project_id else None


def file_hashes(root: Path, files: Any) -> Dict[str, str]:
    """Content hash of each source file, by path relative to ``root`` (the reuse key of clause 37d)."""
    root = Path(root)
    found = {}
    for path in files:
        try:
            found[Path(path).relative_to(root).as_posix()] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        except (OSError, ValueError):
            continue
    return found


def changed_files(before: Dict[str, str], current: Dict[str, str]) -> Tuple[Set[str], Set[str]]:
    """Files new or edited since ``before``, and files it had that are gone."""
    changed = {path for path, digest in current.items() if before.get(path) != digest}
    return changed, set(before) - set(current)
