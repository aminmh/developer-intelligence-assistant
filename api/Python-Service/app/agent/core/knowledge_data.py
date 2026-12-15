"""Plugin knowledge data: ``knowledge.yml`` files, schema ``plugin-knowledge-1``.

Spec: @.archcore/framework-version-up-to-date/framework-version-support.spec.md (rule 1, F1-F2).

A framework plugin keeps the knowledge that is a list (packages and verified ranges here; names,
aliases and file locations as the lists move in) in one data file beside its code. Structural
parsing stays in Python. The file is read as data with ``yaml.safe_load`` and validated here; an
invalid file raises ``KnowledgeDataError`` so the registry can report the plugin as failed instead
of guessing.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from agent.core.versions import VersionRange

SCHEMA = "plugin-knowledge-1"
DEFAULT_FILE = "knowledge.yml"
_TOP_KEYS = {"schema", "framework", "language", "packages"}
_PACKAGE_KEYS = {"name", "supported"}


class KnowledgeDataError(ValueError):
    """A ``knowledge.yml`` that is missing, unreadable or not ``plugin-knowledge-1``."""


@dataclass(frozen=True)
class PackageRange:
    """One of the framework's own packages and the range its fixtures prove.

    ``supported`` is None when the file declares ``supported: null`` (no line verified yet);
    ``error`` names a range that could not be parsed. Either way the version counts as unverified.
    """

    name: str
    text: str | None
    supported: VersionRange | None
    error: str | None = None


@dataclass(frozen=True)
class PluginKnowledge:
    path: Path
    subject: str                         # the framework (or language) the file describes
    packages: tuple[PackageRange, ...]

    @property
    def package_names(self) -> tuple[str, ...]:
        return tuple(package.name for package in self.packages)

    def package(self, name: str) -> PackageRange | None:
        return next((package for package in self.packages if package.name == name), None)

    def supported(self, name: str) -> VersionRange | None:
        package = self.package(name)
        return package.supported if package else None


def knowledge_for(plugin: object) -> PluginKnowledge | None:
    """The ``knowledge.yml`` a plugin declares through ``knowledge_file``, beside the plugin's module.

    None when the plugin declares none; raises ``KnowledgeDataError`` when the file is missing or
    invalid. Loaded once per file version, so detection and collection may call it freely.
    """
    file_name = getattr(plugin, "knowledge_file", None)
    if not file_name:
        return None
    path = Path(inspect.getfile(type(plugin))).parent / file_name
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        stamp = None
    return _load_cached(str(path), stamp)


@lru_cache(maxsize=64)
def _load_cached(path: str, stamp: int | None) -> PluginKnowledge:
    return load_plugin_knowledge(Path(path).parent, Path(path).name)


def load_plugin_knowledge(plugin_dir: str | Path, file_name: str = DEFAULT_FILE) -> PluginKnowledge:
    """Read and validate ``<plugin_dir>/<file_name>``; raise ``KnowledgeDataError`` with the reason."""
    import yaml

    path = Path(plugin_dir) / file_name
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise KnowledgeDataError(f"{file_name} is missing") from exc
    except (OSError, yaml.YAMLError) as exc:
        raise KnowledgeDataError(f"{file_name} is unreadable: {exc}"[:300]) from exc
    return parse_plugin_knowledge(data, path)


def parse_plugin_knowledge(data: object, path: Path) -> PluginKnowledge:
    name = path.name
    if not isinstance(data, dict):
        raise KnowledgeDataError(f"{name} is not a mapping")
    if data.get("schema") != SCHEMA:
        raise KnowledgeDataError(f"{name} has schema {data.get('schema')!r}, expected {SCHEMA!r}")
    unknown = set(data) - _TOP_KEYS
    if unknown:
        raise KnowledgeDataError(f"{name} has unknown keys: {', '.join(sorted(map(str, unknown)))}")
    subject = data.get("framework") or data.get("language")
    if not isinstance(subject, str) or not subject:
        raise KnowledgeDataError(f"{name} names no framework or language")
    rows = data.get("packages")
    if not isinstance(rows, list) or not rows:
        raise KnowledgeDataError(f"{name} lists no packages")
    packages = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str) or "supported" not in row:
            raise KnowledgeDataError(f"{name}: every package needs a name and a supported range")
        if set(row) - _PACKAGE_KEYS:
            raise KnowledgeDataError(f"{name}: package {row['name']} has unknown keys")
        packages.append(_package(row["name"], row["supported"]))
    return PluginKnowledge(path=path, subject=subject, packages=tuple(packages))


def _package(name: str, supported: object) -> PackageRange:
    if supported is None:
        return PackageRange(name, None, None)
    text = str(supported)
    try:
        return PackageRange(name, text, VersionRange.parse(text))
    except ValueError as exc:            # F2: kept, so collect can name the bad range
        return PackageRange(name, text, None, error=f"unparsable supported range {text!r}: {exc}")
