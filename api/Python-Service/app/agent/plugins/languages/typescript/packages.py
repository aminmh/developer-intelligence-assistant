"""JavaScript ``installed_packages``: what npm, pnpm and Yarn lockfiles pin, read as data.

Spec: @.archcore/framework-version-up-to-date/framework-version-support.spec.md (rule 2, surface).
No package manager is run. Each lockfile is read for the packages one application depends on
directly; in a monorepo the lockfile nearest the application root wins, then its parents up to the
revision root (plan hazard: front-end detection reads the app's ``package.json`` while the lockfile
sits at the repository root).
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path, PurePosixPath

from agent.core.knowledge_data import KnowledgeDataError, knowledge_for
from agent.core.records import PackageRecord
from agent.core.revision import RevisionContext
from agent.core.versions import InstalledVersion, parse_version, resolve_installed

LOCKFILES = ("package-lock.json", "pnpm-lock.yaml", "yarn.lock")
_MAX_LOCK_BYTES = 64 * 1024 * 1024
_DEPENDENCY_KEYS = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")


class LockfileError(ValueError):
    """A lockfile that exists but cannot be read."""


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def manifest_dependencies(app_dir: Path) -> tuple[dict[str, str], set[str]]:
    """``({name: constraint}, dev names)`` from ``package.json``; peer constraints only fill gaps."""
    data = _read_json(app_dir / "package.json")
    constraints: dict[str, str] = {}
    for key in ("peerDependencies", "optionalDependencies", "devDependencies", "dependencies"):
        if isinstance(data.get(key), dict):
            constraints.update({str(name): str(value) for name, value in data[key].items()})
    dev = set(data["devDependencies"]) if isinstance(data.get("devDependencies"), dict) else set()
    return constraints, dev - set(data.get("dependencies") or {})


def nearest_lockfile(root: Path, app_relative: str = "") -> tuple[Path, str] | None:
    """``(lockfile, app path relative to the lockfile's folder)``: the app folder first, then its parents."""
    parts = PurePosixPath(app_relative).parts if app_relative else ()
    for depth in range(len(parts), -1, -1):
        folder = Path(root, *parts[:depth])
        for name in LOCKFILES:
            if (folder / name).is_file():
                return folder / name, PurePosixPath(*parts[depth:]).as_posix() if parts[depth:] else ""
    return None


def locked_versions(lockfile: Path, app_path: str = "", constraints: dict[str, str] | None = None) -> dict[str, str]:
    """``{name: version}`` for the packages the app at ``app_path`` (relative to the lockfile) resolves.

    Raises ``LockfileError`` for an unreadable or oversized lockfile.
    """
    stamp = _stamp(lockfile)
    if stamp is None:
        return {}
    if stamp[1] > _MAX_LOCK_BYTES:
        raise LockfileError(f"{lockfile.name} is too large")
    frozen = tuple(sorted((constraints or {}).items()))
    return dict(_locked_versions(str(lockfile), stamp, app_path, frozen))


@lru_cache(maxsize=32)
def _locked_versions(lockfile: str, stamp, app_path: str, constraints: tuple) -> tuple[tuple[str, str], ...]:
    path = Path(lockfile)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise LockfileError(f"{path.name} is unreadable") from exc
    if path.name == "package-lock.json":
        found = _npm(text, app_path)
    elif path.name == "pnpm-lock.yaml":
        found = _pnpm(text, app_path)
    else:
        found = _yarn(text, dict(constraints))
    return tuple(sorted(found.items()))


def _npm(text: str, app_path: str) -> dict[str, str]:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise LockfileError("package-lock.json is unreadable") from exc
    found: dict[str, str] = {}
    packages = data.get("packages") if isinstance(data, dict) else None
    if isinstance(packages, dict):                       # lockfileVersion 2 and 3
        prefixes = [f"{app_path}/node_modules/" if app_path else None, "node_modules/"]
        for prefix in [p for p in prefixes if p]:
            for key, row in packages.items():
                if not key.startswith(prefix) or not isinstance(row, dict):
                    continue
                name = key[len(prefix):]
                if "/node_modules/" in name or name in found or not isinstance(row.get("version"), str):
                    continue
                found[name] = row["version"]
        return found
    dependencies = data.get("dependencies") if isinstance(data, dict) else None
    if isinstance(dependencies, dict):                   # lockfileVersion 1
        for name, row in dependencies.items():
            if isinstance(row, dict) and isinstance(row.get("version"), str):
                found[name] = row["version"]
    return found


def _pnpm(text: str, app_path: str) -> dict[str, str]:
    import yaml

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise LockfileError("pnpm-lock.yaml is unreadable") from exc
    if not isinstance(data, dict):
        raise LockfileError("pnpm-lock.yaml is unreadable")
    importers = data.get("importers")
    importer = (importers.get(app_path or ".") if isinstance(importers, dict) else None) or data
    found: dict[str, str] = {}
    for key in _DEPENDENCY_KEYS:
        rows = importer.get(key) if isinstance(importer, dict) else None
        for name, row in (rows or {}).items() if isinstance(rows, dict) else ():
            version = row.get("version") if isinstance(row, dict) else row
            if isinstance(version, (str, int, float)):
                cleaned = re.sub(r"\(.*$", "", str(version)).split("_", 1)[0]   # 3.4.21(typescript@5.4.0)
                if parse_version(cleaned) is not None:
                    found.setdefault(str(name), cleaned)
    return found


_YARN_HEADER = re.compile(r'^(?P<specs>[^\s#][^\n]*):\s*$')
_YARN_VERSION = re.compile(r'^\s+version:?\s+"?(?P<version>[^"\s]+)"?\s*$')


def _yarn(text: str, constraints: dict[str, str]) -> dict[str, str]:
    """Classic and Berry ``yarn.lock``: a name resolves when one entry matches its manifest constraint."""
    candidates: dict[str, dict[str, str]] = {}            # name -> {specifier range: version}
    specs: list[tuple[str, str]] = []
    for line in text.splitlines():
        header = _YARN_HEADER.match(line)
        if header and not line.startswith(" "):
            specs = [_split_spec(spec.strip().strip('"')) for spec in header.group("specs").split(",")]
            continue
        version = _YARN_VERSION.match(line)
        if version and specs:
            for name, wanted in specs:
                if name:
                    candidates.setdefault(name, {})[wanted] = version.group("version")
            specs = []
    found: dict[str, str] = {}
    for name, entries in candidates.items():
        wanted = constraints.get(name)
        if wanted is not None and wanted in entries:
            found[name] = entries[wanted]
        elif len(set(entries.values())) == 1:
            found[name] = next(iter(entries.values()))
    return found


def _split_spec(spec: str) -> tuple[str, str]:
    """``@angular/core@^15.0.4`` → (``@angular/core``, ``^15.0.4``); Berry's ``npm:`` prefix is dropped."""
    at = spec.find("@", 1)
    if at < 0:
        return "", ""
    return spec[:at], spec[at + 1:].removeprefix("npm:")


# -- framework versions ---------------------------------------------------------------------------

def installed_framework_version(plugin: object, root: Path, app_relative: str = "") -> InstalledVersion:
    """The installed version of a front-end framework plugin's own packages for one application."""
    try:
        knowledge = knowledge_for(plugin)
    except KnowledgeDataError as exc:
        return InstalledVersion(None, None, "unknown", str(exc))
    if knowledge is None:
        return InstalledVersion(None, None, "unknown")
    constraints, _dev = manifest_dependencies(Path(root, app_relative))
    located = nearest_lockfile(Path(root), app_relative)
    locked, problem = {}, None
    if located is not None:
        try:
            locked = locked_versions(located[0], located[1], constraints)
        except LockfileError as exc:
            problem = f"{exc}, so the constraint was used."
    return resolve_installed(knowledge.package_names, locked, constraints, problem)


# -- INSTALLED_PACKAGES -----------------------------------------------------------------------------

def provide_installed_packages(context: RevisionContext) -> list[PackageRecord]:
    """The packages the revision root's lockfile pins for the root application; none without a lockfile."""
    from agent.interfaces.capabilities import CapabilityUnavailable

    located = nearest_lockfile(context.root)
    if located is None:
        return []
    lockfile = located[0].name
    constraints, dev = manifest_dependencies(context.root)
    try:
        locked = locked_versions(located[0], "", constraints)
    except LockfileError as exc:
        raise CapabilityUnavailable(f"{exc}, so installed versions are unknown.") from exc
    return [PackageRecord(ecosystem="npm", name=name, version=version, tag=version, lockfile=lockfile,
                          path=f"node_modules/{name}", dev=name in dev)
            for name, version in sorted(locked.items())]
