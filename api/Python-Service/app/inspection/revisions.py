"""An indexed revision's symbols and source: definitions, per-symbol source hashes and diff mapping."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import re
import zipfile
from typing import Any, Callable

from telemetry.symbols import relative_path

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def snapshot_definitions(project_id: str, commit_sha: str) -> list[dict]:
    """Read the immutable Phase 0 Symbol snapshot; never inspect legacy rows."""
    from inspection.service import InspectionService
    from telemetry.snapshot import storage_id

    collection = "sym_snapshot_" + storage_id(project_id, commit_sha, "")
    service = InspectionService()
    result: list[dict] = []
    offset = 0
    while True:
        page = service.list_definitions(collection, offset=offset, limit=200)
        items = page.get("items", [])
        result.extend(items)
        if len(items) < 200:
            break
        offset += len(items)
    return result


def snapshot_symbol_definitions(project_id: str, commit_sha: str, symbol_ids: list[str]) -> list[dict]:
    """The definitions of just ``symbol_ids`` in the immutable Symbol snapshot, by indexed lookup.

    A request needing one handler should not read every definition of the revision (``snapshot_definitions``).
    """
    from inspection.service import InspectionService
    from telemetry.snapshot import storage_id

    collection = "sym_snapshot_" + storage_id(project_id, commit_sha, "")
    service = InspectionService()
    found: list[dict] = []
    for symbol_id in symbol_ids[:20]:
        found.extend(row for row in service.resolve_symbol(collection, symbol_id) if row.get("symbol_id") == symbol_id)
    return found


def definition_map(definitions: list[dict]) -> dict[str, dict]:
    result = {}
    for item in definitions:
        symbol_id = item.get("symbol_id")
        file = item.get("file")
        line = item.get("line")
        try:
            safe_file = relative_path(file) if isinstance(file, str) else ""
        except ValueError:
            continue
        if (isinstance(symbol_id, str) and safe_file
                and isinstance(line, int) and line > 0):
            result[symbol_id] = {
                "symbol_id": symbol_id,
                "name": str(item.get("fqn") or item.get("name") or symbol_id)[:300],
                "file": safe_file,
                "line": line,
                "end_line": item.get("end_line") if isinstance(item.get("end_line"), int) else line,
            }
    return result


class RevisionUnavailable(ValueError):
    """The indexed revision or its source cannot be used."""


@dataclass
class Revision:
    snapshot: dict[str, Any]
    definitions: dict[str, dict]
    archive_loader: Callable[[], bytes]

    @property
    def revision_id(self) -> str:
        return self.snapshot["revision_id"]


def load_revision(project_id: str, revision_id: str, registry=None) -> Revision:
    from telemetry.snapshot import runtime_reference, source_reference

    if registry is None:
        from telemetry.registry import default_registry
        registry = default_registry()
    snapshot = registry.get_by_revision_id(project_id, revision_id)
    if snapshot is None or snapshot.get("state") != "ready" or not snapshot.get("commit_sha"):
        raise RevisionUnavailable("The selected revision is not indexed. Index it and retry.")
    # A working tree's metadata ``commit_sha`` is the commit it started from; its own symbols live
    # under its ``wt_`` reference (@.archcore/regression/working-trees-are-verification-candidates.adr.md).
    reference = runtime_reference(project_id, snapshot) or snapshot["commit_sha"]
    definitions = definition_map(snapshot_definitions(project_id, reference))
    archive_key = registry.archive_key(project_id, source_reference(snapshot))
    cache: dict[str, bytes] = {}

    def archive_loader() -> bytes:
        if "data" not in cache:
            if not archive_key:
                raise RevisionUnavailable("The source archive for this revision is no longer available.")
            from index.storage import storage
            cache["data"] = storage.get_snapshot_archive(archive_key)
        return cache["data"]

    return Revision({**snapshot, "project_id": project_id, "archive_key": archive_key}, definitions, archive_loader)


def symbol_hashes(archive: bytes, definitions: dict[str, dict], symbol_ids: list[str]) -> dict[str, str]:
    """Hash each symbol's own source lines so a later revision can tell whether it changed."""
    wanted = [symbol for symbol in symbol_ids if symbol in definitions]
    files: dict[str, list[str]] = {}
    result: dict[str, str] = {}
    try:
        with zipfile.ZipFile(BytesIO(archive)) as bundle:
            for symbol_id in wanted:
                definition = definitions[symbol_id]
                path = definition["file"]
                if path not in files:
                    try:
                        files[path] = bundle.read(path).decode("utf-8", errors="replace").splitlines()
                    except KeyError:
                        files[path] = []
                lines = files[path]
                if not lines:
                    continue
                start, end = definition["line"], max(definition["line"], definition["end_line"])
                body = "\n".join(line.rstrip() for line in lines[start - 1:end])
                result[symbol_id] = sha256(body.encode("utf-8")).hexdigest()
    except (zipfile.BadZipFile, OSError) as exc:
        raise RevisionUnavailable("Indexed source is unavailable for this revision.") from exc
    return result


def changed_symbols(diff: str, definitions: dict[str, dict]) -> tuple[list[dict[str, Any]], list[str]]:
    """Map unified-diff hunks (old side) to the symbols whose line ranges they touch."""
    hunks: list[dict[str, Any]] = []
    path = None
    for line in diff.splitlines():
        if line.startswith("--- "):
            candidate = line[4:].split("\t")[0].strip()
            path = None if candidate == "/dev/null" else re.sub(r"^a/", "", candidate)
        elif line.startswith("+++ ") and path is None:
            candidate = line[4:].split("\t")[0].strip()
            path = None if candidate == "/dev/null" else re.sub(r"^b/", "", candidate)
        elif (match := _HUNK.match(line)) and path:
            start, count = int(match.group(1)), int(match.group(2) or 1)
            hunks.append({"id": f"h{len(hunks) + 1}", "file": path, "start": start,
                          "end": start + max(count, 1) - 1, "text": []})
        elif hunks and line[:1] in {"+", "-", " "}:
            hunks[-1]["text"].append(line)
    by_file: dict[str, list[dict]] = {}
    for definition in definitions.values():
        by_file.setdefault(definition["file"], []).append(definition)
    touched: list[str] = []
    for hunk in hunks:
        hunk["text"] = "\n".join(hunk["text"])[:4000]
        hunk["symbol_ids"] = []
        candidates = [item for item in by_file.get(hunk["file"], [])
                      if item["line"] <= hunk["end"] and max(item["line"], item["end_line"]) >= hunk["start"]]
        # Prefer the innermost definitions (methods over their class).
        candidates.sort(key=lambda item: max(item["line"], item["end_line"]) - item["line"])
        innermost = [item for item in candidates
                     if not any(other is not item and other["line"] >= item["line"]
                                and max(other["line"], other["end_line"]) <= max(item["line"], item["end_line"])
                                for other in candidates)]
        for item in innermost:
            hunk["symbol_ids"].append(item["symbol_id"])
            if item["symbol_id"] not in touched:
                touched.append(item["symbol_id"])
    return hunks, touched
