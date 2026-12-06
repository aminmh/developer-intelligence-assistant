"""CODEOWNERS assignment for check-ins (.archcore/check-in-calendar/check-in-rules.spec.md 11-12, F2).

Owners come from the CODEOWNERS file of the issue revision's snapshot and resolve to project members only through
the per-project owner map (.archcore/check-in-calendar/check-in-rules-compare-revisions-and-map-codeowners.adr.md).
Patterns follow GitHub's rules: the last matching line wins; a leading or inner slash anchors at the root; ``*`` stays
within a path segment, ``**`` crosses segments; a pattern naming a directory covers everything under it.
"""
from __future__ import annotations

import logging
import re
import zipfile
from io import BytesIO
from typing import Any, Callable

logger = logging.getLogger(__name__)

# GitHub looks in this order and uses the first file it finds.
CODEOWNERS_PATHS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")
MAX_CODEOWNERS_BYTES = 128 * 1024


def _pattern_regex(pattern: str) -> re.Pattern[str]:
    anchored = pattern.startswith("/") or "/" in pattern.rstrip("/")
    body = pattern.strip("/")
    out, index = "", 0
    while index < len(body):
        if body.startswith("**/", index):
            out, index = out + "(?:.*/)?", index + 3
        elif body.startswith("**", index):
            out, index = out + ".*", index + 2
        elif body[index] == "*":
            out, index = out + "[^/]*", index + 1
        elif body[index] == "?":
            out, index = out + "[^/]", index + 1
        else:
            out, index = out + re.escape(body[index]), index + 1
    prefix = "^" if anchored else "^(?:.*/)?"
    # A match may end at a directory boundary: the pattern then covers everything under that directory.
    return re.compile(prefix + out + "(?:/.*)?$")


def parse_codeowners(text: str) -> list[tuple[re.Pattern[str], list[str]]]:
    """(pattern, owners) per line, owners lowercased; comments and blank lines are skipped."""
    entries = []
    for line in text.splitlines():
        line = line.split(" #", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        pattern, *owners = line.split()
        entries.append((_pattern_regex(pattern), [owner.lower() for owner in owners]))
    return entries


def owners_for(entries: list[tuple[re.Pattern[str], list[str]]], path: str) -> list[str]:
    """Owners of the last line matching ``path``; an empty list when that line names no owner or none matches."""
    path = path.lstrip("/")
    for regex, owners in reversed(entries):
        if regex.match(path):
            return owners
    return []


def _read_codeowners(archive: bytes) -> str | None:
    with zipfile.ZipFile(BytesIO(archive)) as bundle:
        for path in CODEOWNERS_PATHS:
            try:
                info = bundle.getinfo(path)
            except KeyError:
                continue
            if info.file_size <= MAX_CODEOWNERS_BYTES:
                return bundle.read(path).decode("utf-8", errors="replace")
    return None


def codeowners_resolver(project_id: str, store: Any, *, registry: Any,
                        archive_loader: Callable[[str], bytes]) -> Callable[[dict[str, Any]], str | None]:
    """A function from an issue to the mapped member owning its innermost in-app frame, or None.

    CODEOWNERS is read once per revision; any failure to read it skips this source (spec F2).
    """
    cache: dict[str, list[tuple[re.Pattern[str], list[str]]]] = {}
    owner_map = store.owner_map(project_id)

    def entries_for(revision_id: str) -> list[tuple[re.Pattern[str], list[str]]]:
        if revision_id not in cache:
            try:
                row = registry.get_by_revision_id(project_id, revision_id)
                text = _read_codeowners(archive_loader(row["archive_key"])) if row and row.get("archive_key") else None
                cache[revision_id] = parse_codeowners(text) if text else []
            except Exception:  # noqa: BLE001 — F2: assignment falls through to the next source
                logger.warning("checkin_codeowners_unavailable project=%s revision=%s", project_id, revision_id,
                               exc_info=True)
                cache[revision_id] = []
        return cache[revision_id]

    def resolve(issue: dict[str, Any]) -> str | None:
        frames = [frame for frame in issue.get("frames") or [] if isinstance(frame, dict) and frame.get("path")]
        revision_id = issue.get("revision_id")
        if not frames or not revision_id or not owner_map:
            return None
        owners = owners_for(entries_for(revision_id), str(frames[0]["path"]))
        return next((owner_map[owner] for owner in owners if owner in owner_map), None)

    return resolve
