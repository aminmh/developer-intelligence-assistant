"""Automated Live screens setup: the changes a front end and the back end that relays its screen views need.

Built from each project's newest ready indexed revision and returned as a unified diff per repository, so a
developer applies them with ``git apply --3way``, a coding agent applies them in its checkout, or the desktop helper
applies them after its approval dialog. Nothing here writes to a developer's files.

Spec: @.archcore/frontend-assist/live-screens-setup-patch.spec.md
"""

from __future__ import annotations

import difflib
import json
import re
from pathlib import Path
from typing import Any, Callable

_PROJECT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
RELAY = "/_indexer/browser"
MAX_SOURCE_BYTES = 2_000_000

SourceFor = Callable[[str], "tuple[dict[str, Any], Path]"]


class SetupNeedsBackend(ValueError):
    """No single project provides a contract the front end consumes: the caller names the back end."""

    def __init__(self, candidates: list[str]):
        self.candidates = candidates
        super().__init__("Name the back end that serves this front end"
                         + (f": one of {', '.join(candidates)}." if candidates else "."))


def _valid(project_id: str) -> str:
    if not isinstance(project_id, str) or not _PROJECT_ID.match(project_id):
        raise ValueError("Invalid project ID.")
    return project_id


def find_backend(frontend: str, requested: str | None = None, *, store: Any = None) -> tuple[str, str]:
    """(back end, how it was found): the named one, else the single project providing a contract the front end
    consumes. Raises :class:`SetupNeedsBackend` with the candidates when there is not exactly one."""
    _valid(frontend)
    if requested:
        return _valid(requested), "named"
    if store is None:
        from api_contracts.service import contract_service
        store = contract_service.store
    providers: set[str] = set()
    for attachment in store.list_attachments(project_id=frontend):
        if attachment.get("role") != "consumer":
            continue
        for row in store.list_attachments(source_id=attachment["source_id"]):
            if row.get("role") == "provider" and row.get("project_id") != frontend and _PROJECT_ID.match(str(row.get("project_id"))):
                providers.add(row["project_id"])
    if len(providers) == 1:
        return providers.pop(), "contracts"
    raise SetupNeedsBackend(sorted(providers))


# ── reading a revision and writing diffs ─────────────────────────────────────

class _Tree:
    """One project's indexed source, and the edits planned for it."""

    def __init__(self, root: Path):
        self.root = root
        self.edits: dict[str, tuple[str | None, str]] = {}      # path -> (before, after); before None for a new file

    def read(self, path: str) -> str | None:
        full = self.root / path
        try:
            if full.is_file() and full.stat().st_size <= MAX_SOURCE_BYTES:
                return full.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        return None

    def current(self, path: str) -> str | None:
        return self.edits[path][1] if path in self.edits else self.read(path)

    def write(self, path: str, text: str) -> None:
        before = self.edits[path][0] if path in self.edits else self.read(path)
        if before != text:
            self.edits[path] = (before, text)

    def diff(self) -> str:
        return "".join(_file_diff(path, before, after) for path, (before, after) in sorted(self.edits.items()))


def _lines(text: str) -> list[str]:
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n\\ No newline at end of file\n"
    return lines


def _file_diff(path: str, before: str | None, after: str) -> str:
    """A git-style unified diff of one file, which ``git apply`` accepts."""
    header = f"diff --git a/{path} b/{path}\n" + ("new file mode 100644\n" if before is None else "")
    body = difflib.unified_diff(_lines(before or ""), _lines(after), fromfile="/dev/null" if before is None else f"a/{path}",
                                tofile=f"b/{path}", n=3)
    return header + "".join(body)


def _default_source_for(project_id: str) -> tuple[dict[str, Any], Path]:
    from agent_tools.source import resolve_source
    from agent_tools.types import ToolContext
    from telemetry.registry import default_registry

    revision = default_registry().latest_ready(project_id)
    if not revision or revision.get("state") != "ready":
        raise LookupError(f"{project_id} has no indexed revision yet. Index it first.")
    source = resolve_source(ToolContext(workflow="chat", project_id=project_id, revision_id=revision["revision_id"]))
    return revision, Path(source.path)


# ── front end ────────────────────────────────────────────────────────────────

def _frontend_changes(tree: _Tree, frontend: str, backend: str | None, out: dict[str, Any]) -> str | None:
    """Plan the front end's edits; returns its framework. Filled in per framework."""
    return None


# ── back end ─────────────────────────────────────────────────────────────────

def backend_kind(tree: _Tree) -> str | None:
    """laravel, symfony, or php from composer.json; None when the project is not a PHP application."""
    text = tree.read("composer.json")
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return "php"
    require = {**(data.get("require") or {}), **(data.get("require-dev") or {})} if isinstance(data, dict) else {}
    if "laravel/framework" in require:
        return "laravel"
    if "symfony/framework-bundle" in require or "symfony/http-kernel" in require:
        return "symfony"
    return "php"


def _backend_changes(tree: _Tree, kind: str, frontend: str, out: dict[str, Any]) -> None:
    """Plan the back end's edits. Filled in per framework."""


# ── entry point ──────────────────────────────────────────────────────────────

def setup_changes(frontend: str, backend: str | None = None, *, store: Any = None,
                  source_for: SourceFor | None = None) -> dict[str, Any]:
    """The changes for ``frontend`` and the back end that relays its views, one diff per repository."""
    source_for = source_for or _default_source_for
    backend_id, how_found = find_backend(frontend, backend, store=store)
    out: dict[str, Any] = {"frontend": frontend, "backend": {"project_id": backend_id, "how_found": how_found, "kind": None},
                           "projects": [], "commands": [], "env": [], "manual": [], "notes": []}

    revision, root = source_for(frontend)
    tree = _Tree(root)
    framework = _frontend_changes(tree, frontend, backend_id, out)
    out["projects"].append({"role": "frontend", "project_id": frontend, "framework": framework,
                            "revision_id": revision.get("revision_id"), "commit_sha": revision.get("commit_sha"),
                            "files": sorted(tree.edits), "diff": tree.diff()})

    revision, root = source_for(backend_id)
    tree = _Tree(root)
    kind = backend_kind(tree)
    out["backend"]["kind"] = kind
    if kind is None:
        out["notes"].append(f"{backend_id} is not a PHP application. The browser relay runs in a PHP back end "
                            "(Laravel, Symfony or plain PHP), so only the front end was changed.")
        return out
    _backend_changes(tree, kind, frontend, out)
    out["projects"].append({"role": "backend", "project_id": backend_id, "framework": kind,
                            "revision_id": revision.get("revision_id"), "commit_sha": revision.get("commit_sha"),
                            "files": sorted(tree.edits), "diff": tree.diff()})
    return out
