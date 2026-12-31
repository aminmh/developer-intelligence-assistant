"""Reads one revision for analysis: its archive as a context, and what the detected plugins say about it.

Used by assessment, regression, the test checks, test priorities and documentation lookup alike.
"""

from __future__ import annotations

import io
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from agent.core.capability import Capability

# Non-source files framework plugins read (manifests and configuration); source files come from the inventory.
_EVIDENCE_SUFFIXES = (".json", ".yaml", ".yml", ".xml", ".neon", ".lock", ".dist")
# Lockfiles give installed framework versions (framework-version-support rule 2); large npm ones exceed MAX_FILE_BYTES.
_LOCKFILES = frozenset({"composer.lock", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"})
MAX_LOCKFILE_BYTES = 32 * 1024 * 1024


def _is_framework_evidence_file(relative: str) -> bool:
    name = relative.rsplit("/", 1)[-1]
    return name.endswith(_EVIDENCE_SUFFIXES) and "/vendor/" not in f"/{relative}" and "/node_modules/" not in f"/{relative}"


@contextmanager
def _extracted(archive_data: bytes, files: list[str]) -> Iterator[tuple[Path, list[str]]]:
    """The inventoried files plus manifests and configuration (never secrets) in a folder, and every file's name."""
    from agent.core.revision import is_secret_path
    from infra.source_archive import MAX_FILE_BYTES, safe_archive_path

    selected = set(files)
    names: list[str] = []
    with tempfile.TemporaryDirectory(prefix="framework-evidence-") as root:
        with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
            for member in archive.infolist():
                relative = safe_archive_path(member.filename)
                if relative and not member.is_dir():
                    names.append(relative)
                limit = MAX_LOCKFILE_BYTES if relative.rsplit("/", 1)[-1] in _LOCKFILES else MAX_FILE_BYTES
                if (not relative or member.is_dir() or member.file_size > limit or is_secret_path(relative)
                        or (relative not in selected and not _is_framework_evidence_file(relative))):
                    continue
                target = Path(root, relative)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(member))
        yield Path(root).resolve(), names


def _of_archive(context: Any, root: Path, names: list[str], app: str) -> Any:
    nested = tuple(app + folder for folder in context.nested)
    context.archive_files = frozenset(name[len(app):] for name in names if name.startswith(app)
                                      and not (nested and name.startswith(nested)))
    context.root_prefix = app
    context.archive_root, context.archive_names = root, frozenset(names)
    return context


@contextmanager
def archive_context(archive_data: bytes, files: list[str], archive_sha256: str | None = None) -> Iterator[Any]:
    """A ``RevisionContext`` over the main application of an archive."""
    from agent.core.revision import RevisionContext

    with _extracted(archive_data, files) as (root, names):
        context = RevisionContext.from_directory(root, archive_sha256=archive_sha256)
        folder = context.root.relative_to(root).as_posix()
        yield _of_archive(context, root, names, "" if folder == "." else folder + "/")


@contextmanager
def archive_contexts(archive_data: bytes, files: list[str], archive_sha256: str | None = None, *,
                     apps: Iterable[str], every: Iterable[str]) -> Iterator[dict[str, Any]]:
    """A ``RevisionContext`` per application folder in ``apps`` ("" or "api/"). ``every`` are all applications of the
    repository: one below another is not part of it. A folder this archive does not have gives an empty context."""
    from agent.core.revision import RevisionContext

    with _extracted(archive_data, files) as (root, names):
        contexts: dict[str, Any] = {}
        shared: dict[str, Any] = {}
        for app in apps:
            Path(root, app).mkdir(parents=True, exist_ok=True)
            context = RevisionContext.from_directory(
                Path(root, app), archive_sha256=archive_sha256, exact=True,
                nested=tuple(other[len(app):] for other in every if other != app and other.startswith(app)))
            context._archive_facts = shared
            contexts[app] = _of_archive(context, root, names, app)
        yield contexts


def collect_capabilities(context: Any, capabilities: set[Capability], registry: Any = None) -> dict[Capability, Any]:
    """``CapabilityCollection`` per capability for one revision."""
    if registry is None:
        from agent import default_registry

        registry = default_registry()
    return {capability: registry.collect(capability, context) for capability in sorted(capabilities, key=lambda c: c.value)}


def _segments(path: str) -> list[str]:
    return [segment for segment in path.split("?", 1)[0].strip("/").split("/") if segment]


def reaches(route_path: str, reference: str) -> bool:
    """Whether a test's path reaches the route: the reference matches the route's last segments
    (route parameters match any value), so helpers that prepend a prefix such as /api still count."""
    route, ref = _segments(route_path), _segments(reference)
    if not ref or len(ref) > len(route) or (len(ref) == 1 and len(route) > 1):
        return False
    tail = route[len(route) - len(ref):]
    return all(part.startswith("{") or part == value for part, value in zip(tail, ref))
