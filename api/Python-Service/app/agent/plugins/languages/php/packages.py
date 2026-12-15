"""PHP ``installed_packages``: what ``composer.lock`` pins, as normalized ``PackageRecord`` rows.

Read as JSON data; Composer is never run. The lockfile names the exact version, the tag as written,
and usually the source commit, which lets the knowledge layer read documentation at exactly the
installed code (@.archcore/knowledge-layer/framework-knowledge-layer.spec.md).
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from agent.core.knowledge_data import KnowledgeDataError, knowledge_for
from agent.core.records import PackageRecord
from agent.core.revision import RevisionContext
from agent.core.versions import InstalledVersion, resolve_installed

LOCKFILE = "composer.lock"
_GITHUB = re.compile(r"github\.com[/:]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")


def normalize_version(tag: str) -> str:
    """``v7.4.18`` → ``7.4.18``; branch aliases such as ``dev-main`` stay as written."""
    return tag[1:] if re.match(r"^v\d", tag) else tag


def github_repository(url: str | None) -> str | None:
    match = _GITHUB.search(url or "")
    return f"{match.group(1)}/{match.group(2)}" if match else None


def namespaces(row: dict) -> tuple[str, ...]:
    """``GuzzleHttp\\`` and the like: the psr-4 and psr-0 prefixes a lockfile entry autoloads, each ending in ``\\``."""
    autoload = row.get("autoload") if isinstance(row.get("autoload"), dict) else {}
    found: set[str] = set()
    for kind in ("psr-4", "psr-0"):
        mapping = autoload.get(kind)
        if isinstance(mapping, dict):
            for prefix in mapping:
                cleaned = str(prefix).strip().strip("\\")
                if cleaned:
                    found.add(cleaned + "\\")
    return tuple(sorted(found))


def _record(row: dict, dev: bool) -> PackageRecord | None:
    name, tag = row.get("name"), row.get("version")
    if not isinstance(name, str) or not isinstance(tag, str) or "/" not in name:
        return None
    source = row.get("source") if isinstance(row.get("source"), dict) else {}
    dist = row.get("dist") if isinstance(row.get("dist"), dict) else {}
    reference = source.get("reference") or dist.get("reference")
    return PackageRecord(ecosystem="composer", name=name, version=normalize_version(tag), tag=tag, lockfile=LOCKFILE,
                         path=f"vendor/{name}", repository=github_repository(source.get("url") or dist.get("url")),
                         reference=reference if isinstance(reference, str) and reference else None, dev=dev,
                         namespaces=namespaces(row))


def provide_installed_packages(context: RevisionContext) -> list[PackageRecord]:
    """Every package in ``composer.lock``; an absent lockfile gives none, an unreadable one raises."""
    from agent.interfaces.capabilities import CapabilityUnavailable

    if not context.exists(LOCKFILE):
        return []
    text = context.read_text(LOCKFILE)
    try:
        data = json.loads(text or "")
    except ValueError as exc:
        raise CapabilityUnavailable("composer.lock is unreadable or too large, so installed versions are unknown.") from exc
    records = []
    for key, dev in (("packages", False), ("packages-dev", True)):
        for row in data.get(key) or []:
            record = _record(row, dev) if isinstance(row, dict) else None
            if record:
                records.append(record)
    return records


# -- framework versions (spec: framework-version-support, rules 2-5) ------------------------------

MANIFEST = "composer.json"
_MAX_LOCK_BYTES = 32 * 1024 * 1024


def composer_versions(root: Path) -> tuple[dict[str, str], dict[str, str], str | None]:
    """``(locked, constraints, lockfile_problem)`` for the Composer project at ``root``.

    ``locked`` maps package names to ``composer.lock`` versions; ``constraints`` holds ``require``
    and ``require-dev`` from ``composer.json``. Read as data, once per file version.
    """
    lock, manifest = Path(root) / LOCKFILE, Path(root) / MANIFEST
    return _composer_versions(str(lock), _stamp(lock), str(manifest), _stamp(manifest))


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


@lru_cache(maxsize=32)
def _composer_versions(lock: str, lock_stamp, manifest: str, manifest_stamp) -> tuple[dict, dict, str | None]:
    locked: dict[str, str] = {}
    problem = None
    if lock_stamp is not None:
        try:
            if lock_stamp[1] > _MAX_LOCK_BYTES:
                raise ValueError("too large")
            data = json.loads(Path(lock).read_text(encoding="utf-8"))
            for key in ("packages", "packages-dev"):
                for row in data.get(key) or []:
                    if isinstance(row, dict) and isinstance(row.get("name"), str) and isinstance(row.get("version"), str):
                        locked[row["name"]] = normalize_version(row["version"])
        except (OSError, ValueError, AttributeError):
            locked, problem = {}, "composer.lock is unreadable or too large, so the constraint was used."
    constraints: dict[str, str] = {}
    if manifest_stamp is not None:
        try:
            data = json.loads(Path(manifest).read_text(encoding="utf-8"))
            for key in ("require", "require-dev"):
                if isinstance(data.get(key), dict):
                    constraints.update({str(k): str(v) for k, v in data[key].items()})
        except (OSError, ValueError, AttributeError):
            pass
    return locked, constraints, problem


def installed_framework_version(plugin: object, root: Path) -> InstalledVersion:
    """The installed version of a Composer framework plugin's own packages (its ``knowledge.yml``)."""
    try:
        knowledge = knowledge_for(plugin)
    except KnowledgeDataError as exc:
        return InstalledVersion(None, None, "unknown", str(exc))
    if knowledge is None:
        return InstalledVersion(None, None, "unknown")
    locked, constraints, problem = composer_versions(root)
    return resolve_installed(knowledge.package_names, locked, constraints, problem)
