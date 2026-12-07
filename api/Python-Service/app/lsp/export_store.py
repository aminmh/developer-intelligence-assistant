"""Stored LSP exports: what each run found and which definitions it covered, for the next run to reuse.

One JSON file per source archive checksum under ``LSP_EXPORT_DIR`` (default ``/app/data/lsp_exports``),
like the repo map. Per language it keeps the content hash of every source file, the definitions whose
references were queried or reused, and the references with the definition each one points at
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

EXPORT_VERSION = 1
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
                               "references": list(state.get("references") or [])}
    return found


def store_export(archive_sha256: Optional[str], identity: Dict[str, Any], export: Dict[str, Any]) -> bool:
    """Persist a run's reuse state; skips revisions without a verified archive or exports without one."""
    languages = reuse_state(export)
    if not _valid(archive_sha256) or not identity.get("project_id") or not languages:
        return False
    record = {"version": EXPORT_VERSION, "project_id": str(identity["project_id"]),
              "revision_id": identity.get("revision_id"), "commit_sha": identity.get("commit_sha"),
              "stored_at": time.time(), "languages": languages}
    directory = export_dir()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{archive_sha256}.json"
    staging = target.with_suffix(".tmp")
    staging.write_text(json.dumps(record), encoding="utf-8")
    os.replace(staging, target)
    latest = _latest_path(str(identity["project_id"]))
    staging = latest.with_suffix(".tmp")
    staging.write_text(json.dumps({"archive_sha256": archive_sha256}), encoding="utf-8")
    os.replace(staging, latest)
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
