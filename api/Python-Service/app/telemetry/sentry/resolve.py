"""Releases → revisions and stack frames → symbols
(.archcore/runtime-telemetry/sentry-runtime-evidence.spec.md clauses 10–14).

Nothing is inferred: a frame that matches no definition stays unresolved and gets no edge.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

_SHA = re.compile(r"(?<![0-9a-f])[0-9a-f]{40}(?![0-9a-f])", re.I)
_CALLABLE_KINDS = ("method", "function")


def release_shas(release: str | None, release_commit: str | None) -> list[str]:
    """Commit SHAs a release names: its last commit, else a 40-hex SHA inside the version (``app@<sha>``)."""
    found: list[str] = []
    for value in (release_commit, release):
        for sha in _SHA.findall(value or ""):
            if sha.lower() not in found:
                found.append(sha.lower())
    return found


def resolve_revision(registry: Any, project_id: str, release: str | None,
                     release_commit: str | None) -> tuple[dict[str, Any] | None, bool]:
    """``(revision row, release_unmatched)``: the release commit's ready revision, else the latest ready one."""
    for sha in release_shas(release, release_commit):
        try:
            row = registry.get(project_id, sha)
        except ValueError:
            continue
        if row and row.get("state") == "ready" and row.get("revision_id"):
            return row, False
    return registry.latest_ready(project_id), True


def _name_key(value: Any) -> str:
    return str(value or "").strip().lstrip("\\").lower()


def _segments(path: Any) -> list[str]:
    return [part for part in str(path or "").replace("\\", "/").split("/") if part and part != "."]


class SymbolIndex:
    """Callable definitions of one revision, looked up by name and by file and line."""

    def __init__(self, definitions: Iterable[dict[str, Any]]):
        self._by_name: dict[str, dict[str, Any]] = {}
        self._callables: list[dict[str, Any]] = []
        for definition in definitions:
            if definition.get("kind") not in _CALLABLE_KINDS or not definition.get("symbol_id"):
                continue
            self._callables.append(definition)
            for key in (definition.get("symbol_id"), definition.get("fqn")):
                if key:
                    self._by_name.setdefault(_name_key(key), definition)

    def by_name(self, frame: dict[str, Any]) -> dict[str, Any] | None:
        """Clause 12: ``Class::method`` (PHP), or ``module.function`` / ``module::function``."""
        function, module = frame.get("function"), frame.get("module")
        candidates = [function]
        if module and function:
            candidates += [f"{module}::{function}", f"{module}.{function}", f"{module}\\{function}"]
        for candidate in candidates:
            found = self._by_name.get(_name_key(candidate)) if candidate else None
            if found:
                return found
        return None

    def by_location(self, frame: dict[str, Any]) -> dict[str, Any] | None:
        """Clause 13: the innermost callable whose file ends like the frame's and whose lines enclose it."""
        line, frame_parts = frame.get("line"), _segments(frame.get("path"))
        if not isinstance(line, int) or not frame_parts:
            return None
        best: tuple[int, int, dict[str, Any]] | None = None
        for definition in self._callables:
            start, end = definition.get("line"), definition.get("end_line") or definition.get("line")
            if not isinstance(start, int) or not isinstance(end, int) or not start <= line <= end:
                continue
            definition_parts = _segments(definition.get("file"))
            shared = 0
            while (shared < min(len(frame_parts), len(definition_parts))
                   and frame_parts[-1 - shared] == definition_parts[-1 - shared]):
                shared += 1
            # The file name alone is too weak unless the frame names nothing more.
            if shared < min(2, len(frame_parts)):
                continue
            rank = (shared, -(end - start))
            if best is None or rank > best[:2]:
                best = (*rank, definition)
        return best[2] if best else None

    def resolve(self, frame: dict[str, Any]) -> dict[str, Any]:
        found, match = self.by_name(frame), "name"
        if found is None:
            found, match = self.by_location(frame), "file_line"
        if found is None:
            return {**frame, "symbol_id": None, "unresolved": True}  # clause 14
        return {**frame, "symbol_id": found["symbol_id"], "fqn": found.get("fqn"), "match": match,
                "unresolved": False}
