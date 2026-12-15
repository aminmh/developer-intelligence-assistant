"""Plugin knowledge data: ``knowledge.yml`` files, schema ``plugin-knowledge-1``.

Spec: @.archcore/framework-version-up-to-date/framework-version-support.spec.md (rules 1, 12-14, F1-F2).

A framework plugin keeps the knowledge that is a list in one data file beside its code: its own
packages and verified ranges, and ``lists`` of names, aliases, file locations, rule tables and doc
sources. Any list entry may carry a ``versions`` range and then applies only inside it. Structural
parsing (how routes are registered, how a closure groups middleware) stays in Python. The file is read as data with ``yaml.safe_load`` and validated here; an
invalid file raises ``KnowledgeDataError`` so the registry can report the plugin as failed instead
of guessing.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from agent.core.versions import VersionRange, parse_version

SCHEMA = "plugin-knowledge-1"
DEFAULT_FILE = "knowledge.yml"
_TOP_KEYS = {"schema", "framework", "language", "packages", "lists"}
_PACKAGE_KEYS = {"name", "supported", "verified"}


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
    verified: str | None = None        # newest release a committed fixture proves (the release check compares to it)


@dataclass(frozen=True)
class ListEntry:
    """One entry of a named list: ``value``, other keys as written, and the range it applies to."""

    value: Any
    versions: VersionRange | None = None
    data: tuple[tuple[str, Any], ...] = ()

    def applies(self, installed: str | None) -> bool:
        """Rules 13-14: inside its range; every entry applies when the installed version is unknown."""
        if self.versions is None or parse_version(installed) is None:
            return True
        return self.versions.contains(installed)

    def as_dict(self) -> dict[str, Any]:
        return {"value": self.value, **dict(self.data)}


@dataclass(frozen=True)
class PluginKnowledge:
    path: Path
    subject: str                         # the framework (or language) the file describes
    packages: tuple[PackageRange, ...]
    lists: dict[str, tuple[ListEntry, ...]] = field(default_factory=dict)

    def entries(self, list_name: str, installed: str | None = None) -> list[dict[str, Any]]:
        """The list's entries that apply at ``installed``, each as ``{"value": ..., other keys}``.

        Raises ``KeyError`` for a list the file does not define, so a misspelt name fails loudly.
        """
        return [entry.as_dict() for entry in self._list(list_name) if entry.applies(installed)]

    def values(self, list_name: str, installed: str | None = None) -> tuple[Any, ...]:
        return tuple(entry.value for entry in self._list(list_name) if entry.applies(installed))

    def at(self, installed: str | None) -> "KnowledgeView":
        return KnowledgeView(self, installed)

    def _list(self, list_name: str) -> tuple[ListEntry, ...]:
        try:
            return self.lists[list_name]
        except KeyError:
            raise KeyError(f"{self.path.name} defines no list {list_name!r}") from None

    @property
    def package_names(self) -> tuple[str, ...]:
        return tuple(package.name for package in self.packages)

    def package(self, name: str) -> PackageRange | None:
        return next((package for package in self.packages if package.name == name), None)

    def supported(self, name: str) -> VersionRange | None:
        package = self.package(name)
        return package.supported if package else None


@dataclass(frozen=True)
class KnowledgeView:
    """A plugin's lists at one installed version (None: unknown, so every entry applies)."""

    knowledge: PluginKnowledge
    installed: str | None

    def entries(self, list_name: str) -> list[dict[str, Any]]:
        return self.knowledge.entries(list_name, self.installed)

    def values(self, list_name: str) -> tuple[Any, ...]:
        return self.knowledge.values(list_name, self.installed)

    def mapping(self, list_name: str, key: str) -> dict[Any, Any]:
        """``{value: entry[key]}`` for the applicable entries."""
        return {entry["value"]: entry.get(key) for entry in self.entries(list_name)}


def lists_for(plugin_class: type, context: Any = None) -> KnowledgeView:
    """A framework plugin's lists for the revision in ``context`` (every entry when ``context`` is None).

    The installed version comes from the plugin's own ``installed_version(root)``. Raises
    ``KnowledgeDataError`` when the plugin's file is missing or invalid; collect reports that as failed.
    """
    plugin = plugin_class()
    knowledge = knowledge_for(plugin)
    if knowledge is None:
        raise KnowledgeDataError(f"{plugin_class.__name__} declares no knowledge_file")
    installed = None
    if context is not None and callable(getattr(plugin, "installed_version", None)):
        installed = plugin.installed_version(Path(context.root)).version
    return knowledge.at(installed)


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
        package = _package(row["name"], row["supported"])
        if row.get("verified") is not None:
            if parse_version(str(row["verified"])) is None:
                raise KnowledgeDataError(f"{name}: package {row['name']} has an invalid verified release")
            package = PackageRange(package.name, package.text, package.supported, package.error, str(row["verified"]))
        packages.append(package)
    return PluginKnowledge(path=path, subject=subject, packages=tuple(packages), lists=_lists(data.get("lists"), name))


def _lists(raw: object, name: str) -> dict[str, tuple[ListEntry, ...]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise KnowledgeDataError(f"{name}: lists is not a mapping")
    lists: dict[str, tuple[ListEntry, ...]] = {}
    for list_name, rows in raw.items():
        if not isinstance(rows, list):
            raise KnowledgeDataError(f"{name}: list {list_name} is not a list")
        entries = []
        for row in rows:
            if not isinstance(row, dict) or "value" not in row:
                raise KnowledgeDataError(f"{name}: every entry of {list_name} needs a value")
            versions = None
            if row.get("versions") is not None:
                try:
                    versions = VersionRange.parse(str(row["versions"]))
                except ValueError as exc:
                    raise KnowledgeDataError(f"{name}: {list_name} entry {row['value']!r} has an invalid range: {exc}") from exc
            data = tuple((str(key), _frozen(value)) for key, value in row.items() if key not in ("value", "versions"))
            entries.append(ListEntry(_frozen(row["value"]), versions, data))
        lists[str(list_name)] = tuple(entries)
    return lists


def _frozen(value: Any) -> Any:
    """Lists become tuples so entries stay hashable and cannot be changed by a caller."""
    if isinstance(value, list):
        return tuple(_frozen(item) for item in value)
    if isinstance(value, dict):
        return {key: _frozen(item) for key, item in value.items()}
    return value


def _package(name: str, supported: object) -> PackageRange:
    if supported is None:
        return PackageRange(name, None, None)
    text = str(supported)
    try:
        return PackageRange(name, text, VersionRange.parse(text))
    except ValueError as exc:            # F2: kept, so collect can name the bad range
        return PackageRange(name, text, None, error=f"unparsable supported range {text!r}: {exc}")
