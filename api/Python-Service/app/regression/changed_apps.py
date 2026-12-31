"""Which applications of a repository a change touches, and their sources (@.archcore/regression/changed-apps-are-read.adr.md).

A repository may hold several applications, such as ``api/`` and ``web/``. Plugins read one application at a time and
name its files from its own folder. A check that knows which files changed opens each application that holds one of
them, asks each about its own files only, and names every file from the repository's root in its answer.

A revision made from Git holds the repository in one folder (``shop/api/app.py``), which nobody sees in their own copy.
Folders and files here leave it out; ``wrapper`` is that folder, to find a file in the archive or the symbol graph.
"""

from __future__ import annotations

import io
import zipfile
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field, fields, replace
from typing import Any, Iterable, Iterator

from agent.core.revision import application_folders, folder_of, main_application

MAX_APPS = 8                     # read for one question; the files of any further one are reported as not read


@dataclass(frozen=True)
class ChangedApps:
    folders: tuple[str, ...]                            # read, the one with most changed files first ("" is the root)
    every: tuple[str, ...]                              # every application of the repository
    changed: tuple[str, ...] = ()                       # changed files
    outside: tuple[str, ...] = ()                       # changed files of no application that is read
    wrapper: str = ""                                   # the folder an archive holds the repository in ("shop/")

    @property
    def unread(self) -> list[str]:
        return [folder for folder in self.every if folder not in self.folders]


@dataclass
class AppTests:
    """One application's tests and the links between its files, as its plugins name them."""

    folder: str = ""
    tests: list[Any] = field(default_factory=list)      # ``test_conventions``
    links: Any = None                                   # ``bootstrap.links.SourceLinks``
    links_failed: bool = False                          # a language's imports could not be read


def label(folder: str) -> str:
    return folder.rstrip("/") or "the repository's root"


def _checksums(archive: bytes) -> dict[str, int]:
    """Every file of an archive. A name that leads out of it is left out, so it never becomes an application's folder."""
    from infra.source_archive import safe_archive_path

    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        return {info.filename: info.CRC for info in bundle.infolist() if not info.is_dir() and safe_archive_path(info.filename)}


def names_of(archive: bytes, wrapper: str = "") -> list[str]:
    return [name.removeprefix(wrapper) for name in _checksums(archive)]


def sha_of(revision: Any) -> str | None:
    """The archive digest stored language facts are keyed by, so an indexed revision's facts are reused."""
    return (getattr(revision, "snapshot", None) or {}).get("archive_sha256")


def _wrapper(*versions: list[str]) -> str:
    """The one folder that holds everything in every version, unless its name says it is part of the project."""
    from inspection.evidence_files import wrapper_of

    found = {wrapper_of(names).split("/")[0] for names in versions if names}
    only = found.pop() if len(found) == 1 else ""
    return only + "/" if only else ""


def repository_apps(*versions: list[str]) -> tuple[str, tuple[str, ...]]:
    """(wrapper, every application folder) of a repository whose versions hold these archive names."""
    wrapper = _wrapper(*versions)
    every = {folder.removeprefix(wrapper) for names in versions for folder in application_folders(names)}
    return wrapper, tuple(sorted(every)) or ("",)


def apps_of(files: Iterable[str], *versions: list[str]) -> ChangedApps:
    """The applications that hold ``files`` (named from the repository's root). Without any, the main one."""
    files = tuple(files)
    wrapper, every = repository_apps(*versions)
    counts = Counter(folder_of(path, every) for path in files)
    touched = sorted((folder for folder in counts if folder is not None), key=lambda folder: (-counts[folder], folder))
    read = tuple(touched[:MAX_APPS]) or (main_application(versions[-1]).removeprefix(wrapper),)
    return ChangedApps(read, every, files, tuple(path for path in files if folder_of(path, every) not in read), wrapper)


def changed_apps(base: bytes, candidate: bytes) -> ChangedApps:
    """The applications that hold a file the two archives do not share, from the archives' checksums."""
    old, new = _checksums(base), _checksums(candidate)
    wrapper = _wrapper(list(old), list(new))
    return apps_of(sorted(path.removeprefix(wrapper) for path in {*old, *new} if old.get(path) != new.get(path)),
                   list(old), list(new))


@contextmanager
def open_apps(archive: bytes, apps: ChangedApps, sha256: str | None = None, *, files: list[str] | None = None) -> Iterator[dict[str, Any]]:
    """``{folder: RevisionContext}`` for the applications to read. ``files`` limits what is extracted besides manifests."""
    from agent.core.evidence import archive_contexts

    with archive_contexts(archive, names_of(archive) if files is None else files, sha256,
                          apps=[apps.wrapper + folder for folder in apps.folders],
                          every=[apps.wrapper + folder for folder in apps.every]) as contexts:
        yield {folder: contexts[apps.wrapper + folder] for folder in apps.folders}


# Fields that name a file or a folder of the application; ``file`` for every other record.
_PATH_RECORDS = {"PackageRecord": ("lockfile", "path"), "CodeRoleRecord": ("pattern", "source"), "ModuleRecord": ("pattern", "source")}


def from_root(record: Any, folder: str) -> Any:
    """A plugin's record with its files named from the repository's root. ``path`` of a route or page is an address."""
    if not folder:
        return record
    names = _PATH_RECORDS.get(type(record).__name__, ("file",))
    present = {item.name for item in fields(record)}
    return replace(record, **{name: folder + getattr(record, name) for name in names if name in present and getattr(record, name)})


def from_app(records: Iterable[Any], folder: str, folders: Iterable[str]) -> list[Any]:
    """The records of one application, files named from its folder: the reverse of ``from_root``."""
    return [replace(record, file=record.file[len(folder):]) if folder else record for record in records
            if folder_of(record.file, folders) == folder]


def merge(collections: dict[str, dict[Any, Any]]) -> dict[Any, Any]:
    """One ``CapabilityCollection`` per capability from several applications', files named from the root."""
    if list(collections) == [""]:
        return collections[""]
    merged: dict[Any, Any] = {}
    for folder, found in collections.items():
        for capability, collection in found.items():
            into = merged.setdefault(capability, type(collection)(capability=capability))
            into.records += [from_root(record, folder) for record in collection.records]
            for name in ("detected", "providers", "gaps", "versions"):
                getattr(into, name).extend(item for item in getattr(collection, name) if item not in getattr(into, name))
            into.unverified.update(collection.unverified)
    return merged


_REPORT_PATHS = {"symbols": "path", "tests": "path", "routes": "handler_path"}


def unwrapped(report: dict[str, Any], wrapper: str) -> dict[str, Any]:
    """A check's report with its files named from the repository's root: the symbol graph names them as archived."""
    if not wrapper:
        return report
    return {**report, **{name: [{**row, key: str(row[key]).removeprefix(wrapper)} if row.get(key) else row for row in report.get(name) or []]
                         for name, key in _REPORT_PATHS.items()}}


def in_app(report: dict[str, Any], folder: str) -> dict[str, Any]:
    """The part of a check's report about one application, files named from its folder. A route whose handler is
    not known stays: it may belong to it."""
    if not folder:
        return report

    return {**report, **{name: [{**row, key: str(row.get(key) or "").removeprefix(folder)} for row in report.get(name) or []
                                if not row.get(key) or str(row[key]).startswith(folder)]
                         for name, key in _REPORT_PATHS.items()}}
