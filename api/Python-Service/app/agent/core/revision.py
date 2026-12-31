"""Read-only view of one extracted revision for framework capability providers.

Providers get the revision's files, bounded text reads, and the language facts
(@api/Python-Service/app/agent/core/facts.py). They never execute project code
and never read secret-bearing files.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from agent.core.types import Project

MAX_TEXT_BYTES = 2 * 1024 * 1024
_SKIP_DIRS = {"vendor", "node_modules", ".git", "var", "storage", "__MACOSX"}
_SECRET_NAMES = {"auth.json", ".git-credentials", "id_rsa", "id_ecdsa", "id_ed25519"}
_MANIFESTS = {"composer.json", "package.json", "pyproject.toml", "go.mod"}
# Python projects without pyproject.toml often have only these. They count only when no manifest above
# exists, so a PHP or JavaScript project with a tooling requirements.txt keeps its root.
_PYTHON_MARKERS = {"requirements.txt", "setup.py", "Pipfile", "manage.py"}
# Folders beside an application: a manifest in them belongs to a fixture, an example or the documentation's tooling.
_SUPPORT_DIRS = {"test", "tests", "__tests__", "spec", "specs", "e2e", "fixtures", "__fixtures__", "testdata",
                 "example", "examples", "docs"}


def is_secret_path(relative: str) -> bool:
    name = relative.rsplit("/", 1)[-1]
    if name.startswith(".env") and not name.endswith((".example", ".dist", ".sample", ".template")):
        return True
    return name in _SECRET_NAMES or name.endswith((".pem", ".key", ".p12", ".pfx"))


def application_root(root: str | Path) -> Path:
    """The shallowest directory holding a dependency manifest, folders of tests, examples and docs left out.
    An archive that wraps the project in one folder may give that folder any name."""
    base = Path(root)
    best: tuple[int, Path] | None = None
    fallback: tuple[int, Path] | None = None
    for directory, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        depth = len(Path(directory).relative_to(base).parts)
        if depth > 0 or filenames or len(dirnames) > 1:
            dirnames[:] = [d for d in dirnames if d.lower() not in _SUPPORT_DIRS]
        if depth > 3:
            dirnames[:] = []
            continue
        if _MANIFESTS & set(filenames):
            if best is None or depth < best[0]:
                best = (depth, Path(directory))
        elif _PYTHON_MARKERS & set(filenames) and (fallback is None or depth < fallback[0]):
            fallback = (depth, Path(directory))
    chosen = best or fallback
    return chosen[1] if chosen else base


def application_folders(names: Iterable[str]) -> list[str]:
    """Every application of a repository, as folders ("" or "api/"), from its file names. The outermost folder with a
    manifest counts: the packages below it belong to it. A Python marker counts only outside those folders."""
    marked: dict[str, set[str]] = {}
    for name in names:
        folders = name.split("/")[:-1]
        if len(folders) <= 3 and not _SKIP_DIRS & set(folders):
            marked.setdefault("/".join([*folders, ""]), set()).add(name.rsplit("/", 1)[-1])
    top = {name.split("/", 1)[0] if "/" in name else "" for name in names}
    wrapper = next(iter(top)) if len(top) == 1 else ""           # one folder around everything may have any name

    def supports(folder: str) -> bool:
        parts = folder.split("/")[:-1]
        return any(part.lower() in _SUPPORT_DIRS for part in (parts[1:] if wrapper and parts[:1] == [wrapper] else parts))

    apps: list[str] = []
    for markers in (_MANIFESTS, _PYTHON_MARKERS):
        for folder in sorted(marked, key=lambda folder: (folder.count("/"), folder)):
            if marked[folder] & markers and not supports(folder) and not any(folder.startswith(app) for app in apps):
                apps.append(folder)
    return sorted(apps)


def main_application(names: Iterable[str]) -> str:
    """The folder ``application_root`` chooses: the shallowest one, one with a real manifest first."""
    names = list(names)
    apps = application_folders(names)
    real = [app for app in apps if any(name.startswith(app) and name[len(app):] in _MANIFESTS for name in names)]
    return min(real or apps, key=lambda app: (app.count("/"), app.split("/")), default="")


def folder_of(path: str, folders: Iterable[str]) -> str | None:
    """The innermost of ``folders`` that holds the file; None when none does."""
    return max((folder for folder in folders if path.startswith(folder)), key=len, default=None)


@dataclass
class RevisionContext:
    """One extracted revision: application root, file list, lazy language facts."""

    root: Path
    files: tuple[str, ...]
    archive_sha256: str | None = None
    # Every file name in the revision (relative to ``root``), including files not extracted here;
    # empty when unknown. Existence checks use it; contents are only ever read from ``files``.
    archive_files: frozenset[str] = frozenset()
    # The application root's folder inside the archive ("app/"), empty when it is the archive root.
    root_prefix: str = ""
    # Folders below the application root that are applications of their own ("app/web/"), so not part of this one.
    nested: tuple[str, ...] = ()
    # The extracted archive and every file name in it: facts are stored for the whole archive.
    archive_root: Path | None = None
    archive_names: frozenset[str] = frozenset()
    _archive_facts: dict[str, Any] = field(default_factory=dict)      # shared by the applications of one archive
    _facts_loader: Callable[[str], Any] | None = None
    _facts: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_directory(cls, root: str | Path, archive_sha256: str | None = None,
                       facts_loader: Callable[[str], Any] | None = None, *, exact: bool = False,
                       nested: tuple[str, ...] = ()) -> "RevisionContext":
        """``exact`` when ``root`` is known to be the application's own folder, so it is not searched for. ``nested``
        are folders below it, from ``root``, that belong to other applications."""
        app_root = Path(root) if exact else application_root(root)
        files: list[str] = []
        for directory, dirnames, filenames in os.walk(app_root):
            dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
            for name in sorted(filenames):
                files.append((Path(directory, name).relative_to(app_root)).as_posix())
        return cls(root=app_root, files=tuple(file for file in files if not file.startswith(nested)) if nested else tuple(files),
                   archive_sha256=archive_sha256, nested=nested, _facts_loader=facts_loader)

    @property
    def project(self) -> Project:
        return Project(root=self.root, files=tuple(self.root / f for f in self.files))

    def exists(self, relative: str) -> bool:
        return relative in set(self.files)

    def glob(self, *suffixes: str, under: str = "") -> list[str]:
        prefix = under.rstrip("/") + "/" if under else ""
        return [f for f in self.files if f.startswith(prefix) and f.lower().endswith(suffixes) and not is_secret_path(f)]

    def read_text(self, relative: str, max_bytes: int = MAX_TEXT_BYTES) -> str | None:
        """File text, or None when missing, too large, outside the root or secret-bearing."""
        if is_secret_path(relative):
            return None
        path = (self.root / relative).resolve()
        try:
            path.relative_to(self.root.resolve())
        except ValueError:
            return None
        try:
            if not path.is_file() or path.is_symlink() or path.stat().st_size > max_bytes:
                return None
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    def facts(self, language: str) -> Any:
        """Language facts (e.g. ``PhpFacts``), loaded once; None when unavailable."""
        if language not in self._facts:
            loader = self._facts_loader or _default_loader(self)
            try:
                self._facts[language] = loader(language)
            except Exception:  # noqa: BLE001 — a missing facts export is a coverage gap, not a crash
                self._facts[language] = None
        return self._facts[language]

    def archive_facts(self, language: str) -> Any:
        """``facts`` for every file of the archive, named from its root, for checks that read the whole revision."""
        if self._facts_loader is not None or language not in _STORED_FACTS or self.archive_root is None:
            return self.facts(language)
        try:
            return _stored_facts(self, language)
        except Exception:  # noqa: BLE001 — a missing facts export is a coverage gap, not a crash
            return None


_STORED_FACTS = ("php", "typescript", "go")          # exported by another program, so kept per archive


def _stored_facts(context: RevisionContext, language: str) -> Any:
    """Facts of the whole archive. Its file names tell whether stored ones were exported for it or for a folder."""
    if language == "go":
        from projects.go_facts import facts_for_workspace
    elif language == "typescript":
        from infra.ts_facts import facts_for_workspace
    else:
        from agent.core.facts import facts_for_workspace

    if language not in context._archive_facts:
        context._archive_facts[language] = facts_for_workspace(context.archive_root or context.root, context.archive_sha256,
                                                               context.archive_names or None)
    return context._archive_facts[language]


def _default_loader(context: RevisionContext) -> Callable[[str], Any]:
    def load(language: str) -> Any:
        if language in _STORED_FACTS:
            facts = _stored_facts(context, language)
            if facts is None or not (context.root_prefix or context.nested):
                return facts
            files = [{**file, "path": path} for file in facts.payload.get("files") or []
                     if str(file.get("path") or "").startswith(context.root_prefix)
                     and not (path := file["path"][len(context.root_prefix):]).startswith(context.nested or ("\0",))]
            return type(facts)({**facts.payload, "files": files})
        if language == "python":  # Python's own ast parser, in process; nothing is imported or run
            from agent.core.python_facts import build_facts

            return build_facts(context)
        if language == "javascript":  # JavaScript and TypeScript through Tree-sitter; nothing is run
            from agent.core.js_facts import build_facts as build_js_facts

            return build_js_facts(context)
        return None
    return load
