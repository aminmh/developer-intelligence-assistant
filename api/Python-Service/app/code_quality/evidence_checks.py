"""Shared helpers for the evidence-category checks (gap-closing plan, Phase 3).

The checks for process, testing, documentation, localization and accessibility read only
bounded, read-only evidence: the revision's evidence files (``evidence_files.classify``) and
records that plugins provide. They never run project commands, builds or tests, and name no
framework. Toolchain knowledge here is per language ecosystem (PHP, Node.js, Python), as the
evidence inventory already is.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable

MAX_FINDINGS_PER_CHECK = 40


def files_of_kind(context: Any, *kinds: str) -> list[str]:
    from code_quality.evidence_files import classify

    return [path for path in context.files if classify(path) in kinds]


def line_of(text: str, pattern: str | re.Pattern[str], start: int = 1) -> int:
    """1-based line of the first match (a substring or a compiled pattern) at or after ``start``."""
    for index, row in enumerate(text.splitlines()[start - 1:], start):
        if (pattern.search(row) if isinstance(pattern, re.Pattern) else pattern in row):
            return index
    return 1


def finding(file: str, line: int, rule: str, category: str, severity: str, message: str) -> dict[str, Any]:
    return {"file": file, "line": max(1, int(line)), "rule": rule, "category": category,
            "severity": severity, "message": message[:600]}


def capped(findings: list[dict[str, Any]], summary: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Errors first, then warnings, then info, at most MAX_FINDINGS_PER_CHECK; the summary counts the rest."""
    order = {"error": 0, "warning": 1, "info": 2}
    findings.sort(key=lambda row: (order.get(row["severity"], 3), row["file"], row["line"]))
    if len(findings) > MAX_FINDINGS_PER_CHECK:
        summary["findings_truncated"] = len(findings) - MAX_FINDINGS_PER_CHECK
    return findings[:MAX_FINDINGS_PER_CHECK], summary


def plural(count: int, word: str) -> str:
    if count == 1:
        return f"{count} {word}"
    return f"{count} {word}{'es' if word.endswith(('s', 'sh', 'ch', 'x')) else 's'}"


# ── toolchain versions ───────────────────────────────────────────────────────

@dataclass(frozen=True)
class Declared:
    """One place a toolchain version is declared: a pin (``8.2``) or a constraint (``>=8.2``)."""

    toolchain: str
    version: str           # major.minor (or major) as written
    pinned: bool           # an exact runtime choice (version file, image tag) vs a range constraint
    file: str
    line: int
    source: str            # what declares it, e.g. "composer.json require.php"
    from_image: bool = False   # a container or CI image tag rather than a version file or manifest


def toolchain_records(registry: Any = None) -> list[Any]:
    """Every language plugin's ``toolchain`` records (spec rule 38).

    The records are the languages' tooling, not facts about a revision, so checks read them from
    every registered language plugin, whether or not its language was detected.
    """
    from agent.core.capability import Capability

    if registry is None:
        from agent import default_registry

        registry = default_registry()
    records: list[Any] = []
    for plugin in registry.languages.values():
        if Capability.TOOLCHAIN in tuple(getattr(plugin, "capabilities", ()) or ()):
            try:
                records.extend(plugin.provide(Capability.TOOLCHAIN, None) or [])
            except Exception:  # noqa: BLE001 — a plugin without data leaves its tools unrecognized
                continue
    return records


def json_values(data: Any, path: str) -> list[Any]:
    """Values at a dotted JSON path; ``name[]`` walks every item of a list (``packages[].bin``)."""
    values = [data]
    for part in path.split("."):
        many = part.endswith("[]")
        name = part[:-2] if many else part
        found = []
        for value in values:
            child = value.get(name) if isinstance(value, dict) else None
            if many:
                found.extend(child if isinstance(child, list) else [])
            elif child is not None:
                found.append(child)
        values = found
    return values


def _major_minor(text: str) -> str | None:
    match = re.search(r"(\d+)(?:\.(\d+))?", text or "")
    if not match:
        return None
    return match.group(1) + (f".{match.group(2)}" if match.group(2) else "")


def _image_version(reference: str, patterns: tuple[str, ...]) -> str | None:
    """The version tag of an image reference (``docker.io/library/php:8.3-fpm``) whose last path
    segment matches one of the glob patterns."""
    from fnmatch import fnmatchcase

    name, _, tag = reference.rpartition(":")
    if not name or "/" in tag:
        return None
    last = name.rsplit("/", 1)[-1].lower()
    if not any(fnmatchcase(last, pattern) for pattern in patterns):
        return None
    return _major_minor(tag) if re.match(r"\d", tag) else None


def declared_versions(context: Any, records: list[Any] | None = None) -> list[Declared]:
    """Toolchain versions the revision declares, from the language plugins' ``version_source`` and
    ``version_image`` records."""
    records = toolchain_records() if records is None else records
    rows: list[Declared] = []
    for record in records:
        if record.kind != "version_source":
            continue
        for path in record.evidence:
            text = context.read_text(path, 512_000)
            if not text:
                continue
            if record.key is None:
                if (version := _major_minor(text.strip().lstrip("v"))):
                    rows.append(Declared(record.name, version, record.pinned, path, 1, path))
                continue
            try:
                data = json.loads(text)
            except ValueError:
                continue
            for value in json_values(data, record.key):
                if isinstance(value, str) and (version := _major_minor(value)):
                    leaf = record.key.rsplit(".", 1)[-1]
                    rows.append(Declared(record.name, version, record.pinned, path, line_of(text, f'"{leaf}"'),
                                         f"{path} {record.key}"))
    images = [record for record in records if record.kind == "version_image"]
    from code_quality.evidence_files import classify

    for path in context.files:
        kind = classify(path)
        if kind not in ("container", "ci"):
            continue
        text = context.read_text(path, 512_000) or ""
        for number, row in enumerate(text.splitlines(), 1):
            stripped = row.strip()
            if stripped.startswith("#"):
                continue
            if kind == "container" and not re.match(r"(?i)^FROM\s", stripped):
                continue
            if kind == "ci" and not re.match(r"^-?\s*(image|name)\s*:", stripped) and "image:" not in stripped:
                continue
            for token in re.split(r"[\s\"']+", stripped.split("#", 1)[0]):
                for record in images:
                    if (version := _image_version(token, record.evidence)):
                        rows.append(Declared(record.name, version, True, path, number,
                                             f"{'base image' if kind == 'container' else 'CI image'} in {path}",
                                             from_image=True))
    return rows


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def conflicts(rows: Iterable[Declared]) -> list[tuple[Declared, Declared, str]]:
    """Pairs that disagree: two pins with different versions, or a pin below a constraint's lower bound."""
    found = []
    rows = list(rows)
    for toolchain in sorted({row.toolchain for row in rows}):
        pins = [row for row in rows if row.toolchain == toolchain and row.pinned]
        floors = [row for row in rows if row.toolchain == toolchain and not row.pinned]
        # The project's own pin (a version file or manifest setting) is the reference images are compared with.
        reference = next((row for row in pins if not row.from_image), pins[0] if pins else None)
        for pin in pins:
            if reference is not None and pin is not reference and "." in pin.version and "." in reference.version \
                    and pin.version != reference.version:
                found.append((reference, pin, f"{toolchain} {reference.version} in {reference.source} but {pin.version} in {pin.source}"))
        for floor in floors:
            for pin in pins:
                width = min(len(_key(pin.version)), len(_key(floor.version)))
                if _key(pin.version)[:width] < _key(floor.version)[:width]:
                    found.append((floor, pin, f"{toolchain} {pin.version} in {pin.source} is below {floor.source} (at least {floor.version})"))
    return found
