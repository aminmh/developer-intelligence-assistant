"""Path patterns a project leaves out of source reads and scoring: validation, matching and the saved list."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path

MAX_EXCLUSION_PATTERNS = 100
MAX_EXCLUSION_PATTERN_LENGTH = 300


def normalize_exclusion_patterns(value: object) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_EXCLUSION_PATTERNS:
        raise ValueError(f"Provide at most {MAX_EXCLUSION_PATTERNS} exclusion patterns.")
    normalized: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError("Each exclusion pattern must be text.")
        pattern = item.strip().rstrip("/")
        if not pattern:
            continue
        if (len(pattern) > MAX_EXCLUSION_PATTERN_LENGTH or pattern.startswith("/")
                or "\\" in pattern or any(ord(character) < 32 for character in pattern)):
            raise ValueError("Exclusion patterns must be short project-relative paths using '/'.")
        parts = pattern.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise ValueError("Exclusion patterns cannot contain empty, '.' or '..' path segments.")
        if pattern not in normalized:
            normalized.append(pattern)
    return sorted(normalized)


def _matches_segments(pattern: tuple[str, ...], path: tuple[str, ...]) -> bool:
    @lru_cache(maxsize=None)
    def match(pattern_index: int, path_index: int) -> bool:
        if pattern_index == len(pattern):
            return path_index == len(path)
        segment = pattern[pattern_index]
        if segment == "**":
            return (match(pattern_index + 1, path_index)
                    or (path_index < len(path) and match(pattern_index, path_index + 1)))
        return (path_index < len(path)
                and fnmatchcase(path[path_index], segment)
                and match(pattern_index + 1, path_index + 1))

    return match(0, 0)


def matches_exclusion(path: str, patterns: list[str]) -> bool:
    """Match a file or any ancestor directory using project-relative globs."""
    path_parts = tuple(path.split("/"))
    for pattern in patterns:
        pattern_parts = tuple(pattern.split("/"))
        for end in range(1, len(path_parts) + 1):
            if _matches_segments(pattern_parts, path_parts[:end]):
                return True
    return False


def matches_exclusion_in_archive(path: str, patterns: list[str], wrapper: str = "") -> bool:
    """Like ``matches_exclusion``, but a pattern may name the path with or without the archive's wrapper folder."""
    if matches_exclusion(path, patterns):
        return True
    return bool(wrapper) and path.startswith(f"{wrapper}/") and matches_exclusion(path[len(wrapper) + 1:], patterns)


def saved_exclusions(project_id: str, path: Path | None = None) -> list[str]:
    """The patterns a project saved; none before the first assessment created the store.

    Assessment owns the store and writes it. A store that is there but cannot be read raises: an empty list
    would open excluded files to every source read.
    """
    if path is None:
        from data_admin.paths import sqlite_files

        path = sqlite_files()["code_quality"]
    try:
        path.stat()
    except FileNotFoundError:
        return []
    with closing(sqlite3.connect(path, timeout=30)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='assessment_project_exclusions'").fetchone():
            return []
        row = db.execute("SELECT patterns_json FROM assessment_project_exclusions WHERE project_id=?",
                         (project_id,)).fetchone()
    return json.loads(row[0]) if row else []
