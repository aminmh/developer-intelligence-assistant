"""Python ``installed_packages``: what a lockfile pins, as normalized ``PackageRecord`` rows.

Read as data (TOML, JSON, text); pip, uv, Poetry and Pipenv are never run. One source is used, in this
order: ``uv.lock``, ``poetry.lock``, ``Pipfile.lock``, then exact ``==`` pins in ``requirements*.txt``
(``pip freeze`` output is a lock in practice). Ranges such as ``django>=4`` are not installed versions
and give no record, as for the other ecosystems (@api/Python-Service/app/projects/dependencies.py).
"""

from __future__ import annotations

import json
import re
import tomllib

from agent.core.records import PackageRecord
from agent.core.revision import RevisionContext

ECOSYSTEM = "pypi"
_PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*==\s*([A-Za-z0-9.+!_-]+)\s*(?:;.*)?$")
_GITHUB = re.compile(r"github\.com[/:]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:[/@#].*)?$")


def normalize_name(name: str) -> str:
    """PEP 503: ``Django`` → ``django``, ``zope.interface`` → ``zope-interface``."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _record(name: str, version: str, lockfile: str, dev: bool = False, url: str | None = None,
            reference: str | None = None) -> PackageRecord:
    match = _GITHUB.search(url or "")
    return PackageRecord(ecosystem=ECOSYSTEM, name=normalize_name(name), version=version, tag=version, lockfile=lockfile,
                         path="", repository=f"{match.group(1)}/{match.group(2)}" if match else None,
                         reference=reference, dev=dev)


def _toml(context: RevisionContext, path: str) -> dict:
    from agent.interfaces.capabilities import CapabilityUnavailable

    try:
        return tomllib.loads(context.read_text(path) or "")
    except tomllib.TOMLDecodeError as exc:
        raise CapabilityUnavailable(f"{path} is unreadable or too large, so installed versions are unknown.") from exc


def _uv(context: RevisionContext) -> list[PackageRecord]:
    data = _toml(context, "uv.lock")
    packages = [p for p in data.get("package") or [] if isinstance(p, dict)]
    # The project itself is a package with a virtual or editable source; its dev groups name dev-only packages.
    dev_names: set[str] = set()
    for package in packages:
        source = package.get("source") or {}
        if isinstance(source, dict) and ("virtual" in source or "editable" in source):
            for group in (package.get("dev-dependencies") or {}).values():
                dev_names |= {normalize_name(d.get("name", "")) for d in group if isinstance(d, dict)}
    records = []
    for package in packages:
        source = package.get("source") or {}
        if not isinstance(source, dict) or "virtual" in source or "editable" in source:
            continue
        name, version = package.get("name"), package.get("version")
        if isinstance(name, str) and isinstance(version, str):
            git = source.get("git") if isinstance(source.get("git"), str) else None
            records.append(_record(name, version, "uv.lock", normalize_name(name) in dev_names, git,
                                   git.rsplit("#", 1)[1] if git and "#" in git else None))
    return records


def _poetry(context: RevisionContext) -> list[PackageRecord]:
    records = []
    for package in _toml(context, "poetry.lock").get("package") or []:
        if not isinstance(package, dict):
            continue
        name, version = package.get("name"), package.get("version")
        if not isinstance(name, str) or not isinstance(version, str):
            continue
        groups = package.get("groups")
        dev = package.get("category") == "dev" or (isinstance(groups, list) and "main" not in groups and bool(groups))
        source = package.get("source") if isinstance(package.get("source"), dict) else {}
        reference = source.get("resolved_reference") or source.get("reference")
        records.append(_record(name, version, "poetry.lock", dev, source.get("url"),
                               reference if isinstance(reference, str) and reference else None))
    return records


def _pipfile(context: RevisionContext) -> list[PackageRecord]:
    from agent.interfaces.capabilities import CapabilityUnavailable

    try:
        data = json.loads(context.read_text("Pipfile.lock") or "")
    except ValueError as exc:
        raise CapabilityUnavailable("Pipfile.lock is unreadable or too large, so installed versions are unknown.") from exc
    records = []
    for section, dev in (("default", False), ("develop", True)):
        for name, meta in (data.get(section) or {}).items():
            version = str((meta or {}).get("version") or "").lstrip("=") if isinstance(meta, dict) else ""
            if version:
                records.append(_record(name, version, "Pipfile.lock", dev, meta.get("git"), meta.get("ref")))
    return records


def requirement_files(context: RevisionContext) -> list[str]:
    """``requirements.txt``, ``requirements-dev.txt``, ``requirements/base.txt`` and similar, at the root."""
    found = [path for path in context.files
             if re.fullmatch(r"requirements[\w.-]*\.txt", path) or re.fullmatch(r"requirements/[\w.-]+\.txt", path)]
    # The main file first: requirements.txt, then requirements/base.txt and the like, then dev and test files.
    return sorted(found, key=lambda p: (p != "requirements.txt", bool(re.search(r"(dev|test|lint|ci|local)", p)), p))


def _requirements(context: RevisionContext) -> list[PackageRecord]:
    records: dict[str, PackageRecord] = {}
    for path in requirement_files(context):
        dev = bool(re.search(r"(dev|test|lint|ci|local)", path.rsplit("/", 1)[-1]))
        for raw in (context.read_text(path) or "").splitlines():
            match = _PIN.match(raw.split(" #", 1)[0].strip())
            if match:
                record = _record(match.group(1), match.group(2), path, dev)
                if record.name not in records or records[record.name].dev and not dev:
                    records[record.name] = record
    return list(records.values())


def provide_installed_packages(context: RevisionContext) -> list[PackageRecord]:
    """Every package the first available lockfile pins; none without one; an unreadable one raises."""
    for lockfile, read in (("uv.lock", _uv), ("poetry.lock", _poetry), ("Pipfile.lock", _pipfile)):
        if context.exists(lockfile):
            return read(context)
    return _requirements(context)
