"""The Git history kept with a Git-synchronized revision, and how it is read safely.

When the API fetches a branch it also fetches up to ``HISTORY_DEPTH`` commits behind the head and stores them
next to the source archive as a *history artifact*: a stored zip with ``history.bundle`` (a Git bundle of
``refs/heads/history``) and ``shallow`` (the commits whose parents were not fetched). Uploaded archives have none.
Git runs on it with no system or global configuration.
"""

from __future__ import annotations

import io
import os
import posixpath
import re
import subprocess
import zipfile
from pathlib import Path
from typing import Any

HISTORY_REF = "refs/heads/history"
HISTORY_DEPTH = 500
MAX_HISTORY_BYTES = 64 * 1024 * 1024
MAX_SHALLOW_COMMITS = 10_000
BUNDLE_ENTRY = "history.bundle"
SHALLOW_ENTRY = "shallow"
COMMIT_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_ARCHIVE_KEY = re.compile(r"telemetry-sources/[0-9a-f]{64}/[0-9a-f]{64}\.zip")
_HISTORY_KEY = re.compile(r"telemetry-sources/[0-9a-f]{64}/history-(?:[0-9a-f]{40}|[0-9a-f]{64})\.zip")


def pack_history(bundle: bytes, shallow: list[str]) -> bytes:
    """The stored history artifact: the bundle and its shallow boundary, uncompressed."""
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr(BUNDLE_ENTRY, bundle)
        archive.writestr(SHALLOW_ENTRY, "".join(f"{commit}\n" for commit in shallow))
    return output.getvalue()


def unpack_history(data: bytes, commit_sha: str) -> tuple[bytes, list[str]]:
    """``(bundle, shallow commits)`` from a history artifact of ``commit_sha``; ValueError otherwise."""
    if not isinstance(commit_sha, str) or not COMMIT_SHA.fullmatch(commit_sha):
        raise ValueError("The revision commit is invalid.")
    if not isinstance(data, bytes) or not data or len(data) > MAX_HISTORY_BYTES + 1024 * 1024:
        raise ValueError("The history artifact exceeds its size limit.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = {info.filename: info for info in archive.infolist()}
            if set(entries) != {BUNDLE_ENTRY, SHALLOW_ENTRY} or len(archive.infolist()) != 2:
                raise ValueError("The history artifact has unexpected entries.")
            if entries[BUNDLE_ENTRY].file_size > MAX_HISTORY_BYTES or entries[SHALLOW_ENTRY].file_size > 70 * MAX_SHALLOW_COMMITS:
                raise ValueError("The history artifact exceeds its size limit.")
            bundle = archive.read(BUNDLE_ENTRY)
            shallow_text = archive.read(SHALLOW_ENTRY).decode("ascii")
    except (zipfile.BadZipFile, UnicodeError, OSError, KeyError) as exc:
        raise ValueError("The history artifact is malformed.") from exc
    shallow = shallow_text.split()
    if len(shallow) > MAX_SHALLOW_COMMITS or any(not COMMIT_SHA.fullmatch(line) for line in shallow):
        raise ValueError("The history artifact's shallow boundary is invalid.")
    _check_bundle_header(bundle, commit_sha)
    return bundle, shallow


def _check_bundle_header(bundle: bytes, commit_sha: str) -> None:
    """A v2 or v3 bundle with no prerequisites and exactly ``<commit> refs/heads/history``."""
    end = bundle.find(b"\n\n")
    if end < 0 or end > 64 * 1024:
        raise ValueError("The history bundle header is malformed.")
    try:
        lines = bundle[:end].decode("ascii").split("\n")
    except UnicodeError as exc:
        raise ValueError("The history bundle header is malformed.") from exc
    if lines[0] not in {"# v2 git bundle", "# v3 git bundle"}:
        raise ValueError("The history bundle format is not supported.")
    body = [line for line in lines[1:] if not (lines[0] == "# v3 git bundle" and line.startswith("@"))]
    if body != [f"{commit_sha} {HISTORY_REF}"]:
        raise ValueError("The history bundle does not hold exactly the revision's commit.")


def history_key(archive_key: str, commit_sha: str) -> str:
    """Object key of a revision's history artifact, next to its source archive."""
    if not isinstance(archive_key, str) or not _ARCHIVE_KEY.fullmatch(archive_key):
        raise ValueError("Invalid source archive key.")
    if not isinstance(commit_sha, str) or not COMMIT_SHA.fullmatch(commit_sha):
        raise ValueError("Invalid commit.")
    key = f"{posixpath.dirname(archive_key)}/history-{commit_sha}.zip"
    assert _HISTORY_KEY.fullmatch(key)
    return key


def is_history_key(key: str) -> bool:
    return isinstance(key, str) and bool(_HISTORY_KEY.fullmatch(key))


def load_history(project_id: str, snapshot: dict[str, Any], registry: Any = None, storage: Any = None) -> bytes | None:
    """The stored history artifact of a Git revision, or None when the revision has none."""
    commit_sha = snapshot.get("commit_sha")
    if not commit_sha or snapshot.get("dirty") or not COMMIT_SHA.fullmatch(str(commit_sha)):
        return None
    if registry is None:
        from telemetry.registry import default_registry
        registry = default_registry()
    if storage is None:
        from index.storage import storage as default_storage
        storage = default_storage
    archive_key = registry.archive_key(project_id, commit_sha)
    if not archive_key or not _ARCHIVE_KEY.fullmatch(archive_key):
        return None
    try:
        return storage.get_snapshot_archive(history_key(archive_key, commit_sha))
    except Exception as exc:  # noqa: BLE001 — a missing object means "no history"; anything else propagates
        if getattr(exc, "code", None) in {"NoSuchKey", "NoSuchObject"} or isinstance(exc, KeyError):
            return None
        raise


def git_environment(home: Path) -> dict[str, str]:
    """No inherited Git or secret scanner configuration (``BETTERLEAKS_CONFIG*`` would replace the scanner's rules)."""
    return {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": str(home),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
            "LC_ALL": "C"}


def run_git(args: list[str], env: dict[str, str], cwd: Path, timeout: int) -> str:
    run = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, stdin=subprocess.DEVNULL,
                         check=True, timeout=timeout)
    return run.stdout.decode("utf-8", "replace").strip()
