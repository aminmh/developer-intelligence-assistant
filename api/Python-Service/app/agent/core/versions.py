"""Framework versions: verified ranges and the installed version of a revision.

Spec: @.archcore/framework-version-up-to-date/framework-version-support.spec.md (rules 2-5).

A plugin declares, per framework package, the range its fixtures prove (``>=10.0 <13.0``). The
installed version comes from the lockfile, else from the lowest version the manifest constraint
allows, else it is unknown. This module never names an ecosystem: callers pass the locked versions
and constraints they read, so Composer and npm share one resolver. No new runtime dependency.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, Mapping, Sequence

Version = tuple[int, int, int]
Source = Literal["lockfile", "constraint", "unknown"]

_VERSION = re.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.\d+)*(?:[-+].*)?$")
_COMPARATOR = re.compile(r"^(>=|<=|==|=|>|<)?\s*(.+)$")
_WILDCARD = re.compile(r"^v?(\d+)(?:\.(\d+))?\.[x*]$|^v?(\d+)\.[x*](?:\.[x*])?$", re.IGNORECASE)


def parse_version(text: str | None) -> Version | None:
    """``v7.4.18`` → (7, 4, 18); ``11.2`` → (11, 2, 0); a pre-release counts as its release; ``dev-main`` → None."""
    match = _VERSION.match((text or "").strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2) or 0), int(match.group(3) or 0)


def format_version(version: Version) -> str:
    return ".".join(str(part) for part in version)


@dataclass(frozen=True)
class VersionRange:
    """Space-separated comparators, all of which must hold: ``>=10.0 <13.0``. The upper bound is exclusive."""

    text: str
    comparators: tuple[tuple[str, Version], ...]

    @classmethod
    def parse(cls, text: str) -> "VersionRange":
        """Raise ``ValueError`` for an empty range or a comparator that is not ``op version``."""
        parts = (text or "").replace(",", " ").split()
        if not parts:
            raise ValueError("empty version range")
        comparators = []
        for part in parts:
            match = _COMPARATOR.match(part)
            version = parse_version(match.group(2)) if match else None
            if version is None:
                raise ValueError(f"not a version comparator: {part!r}")
            comparators.append((match.group(1) or "==", version))
        return cls(text=" ".join(parts), comparators=tuple(comparators))

    def contains(self, version: str | Version | None) -> bool:
        """True when every comparator holds; False for a version that cannot be read."""
        value = parse_version(version) if isinstance(version, str) or version is None else version
        if value is None:
            return False
        return all(_holds(value, op, bound) for op, bound in self.comparators)

    def below(self, version: str | Version | None) -> bool:
        """True when ``version`` is newer than the range allows: an upper bound (``<``, ``<=``, ``==``) fails."""
        value = parse_version(version) if isinstance(version, str) or version is None else version
        if value is None:
            return False
        return any(not _holds(value, op, bound) and value >= bound
                   for op, bound in self.comparators if op in ("<", "<=", "=", "=="))

    def __str__(self) -> str:
        return self.text


def _holds(value: Version, op: str, bound: Version) -> bool:
    return {">=": value >= bound, ">": value > bound, "<=": value <= bound, "<": value < bound,
            "=": value == bound, "==": value == bound}[op]


def lowest_allowed(constraint: str | None) -> Version | None:
    """The lowest version a Composer or npm constraint allows: ``^11.2`` → (11, 2, 0).

    Alternatives (``^10.0 || ^11.0``, ``^10.0|^11.0``) give their lowest bound. None when any
    alternative has no lower bound (``*``, ``<13``, ``dev-main``, ``workspace:*``), because then the
    constraint says nothing about the installed version.
    """
    text = re.sub(r"@\w+", "", (constraint or "").strip())   # Composer stability flags: 7.4.*@dev
    if not text:
        return None
    bounds = []
    for alternative in re.split(r"\s*\|\|?\s*", text):
        bound = _lower_bound(alternative)
        if bound is None:
            return None
        bounds.append(bound)
    return min(bounds) if bounds else None


def _lower_bound(alternative: str) -> Version | None:
    hyphen = re.match(r"^(\S+)\s+-\s+\S+$", alternative)   # npm: 1.2 - 2.3
    if hyphen:
        return parse_version(hyphen.group(1))
    for part in alternative.replace(",", " ").split():
        if part.startswith(("^", "~")):
            return parse_version(part.lstrip("^~=").lstrip())
        wildcard = _WILDCARD.match(part)
        if wildcard:
            major = wildcard.group(1) or wildcard.group(3)
            return int(major), int(wildcard.group(2) or 0), 0
        if part.startswith(">="):
            return parse_version(part[2:])
        if part.startswith(("<", ">")):
            continue                     # an upper bound, or an exclusive lower one: no exact lowest version
        exact = parse_version(part.lstrip("="))
        if exact is not None:
            return exact
    return None


@dataclass(frozen=True)
class InstalledVersion:
    """The installed version of one framework package and where it came from."""

    package: str | None
    version: str | None
    source: Source
    reason: str | None = None          # why the lockfile was not used, when it was unreadable

    @property
    def label(self) -> str:
        return f"{self.version} ({self.source})" if self.version else "unknown"


def resolve_installed(packages: Sequence[str], locked: Mapping[str, str],
                      constraints: Mapping[str, str], lockfile_problem: str | None = None) -> InstalledVersion:
    """The installed version of a framework from its own packages, first listed first.

    ``locked`` maps package names to lockfile versions and ``constraints`` to manifest constraints.
    Only ``packages`` are read: a related package such as ``doctrine/orm`` never stands in for the
    framework. ``lockfile_problem`` names an unreadable lockfile; it is kept on the result.
    """
    for package in packages:
        version = locked.get(package)
        if version and parse_version(version) is not None:
            return InstalledVersion(package, format_version(parse_version(version)), "lockfile")
    for package in packages:
        lowest = lowest_allowed(constraints.get(package))
        if lowest is not None:
            return InstalledVersion(package, format_version(lowest), "constraint", lockfile_problem)
    named = next((package for package in packages if package in locked or package in constraints), None)
    return InstalledVersion(named, None, "unknown", lockfile_problem)
