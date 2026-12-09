"""Validation and matching for project-scoped assessment path exclusions."""
from __future__ import annotations

from functools import lru_cache
from fnmatch import fnmatchcase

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


def archive_wrapper(names: list[str]) -> str:
    """The one top-level folder holding every entry of an archive (``repo-main/``), or "" when there is none.

    Patterns are written against the project root, but archives made from a git source carry such a wrapper.
    """
    roots = {name.split("/", 1)[0] for name in names if name and not name.startswith("__MACOSX")}
    if len(roots) != 1:
        return ""
    root = next(iter(roots))
    return root if any(name.startswith(f"{root}/") for name in names) else ""


def matches_exclusion_in_archive(path: str, patterns: list[str], wrapper: str = "") -> bool:
    """Like ``matches_exclusion``, but a pattern may name the path with or without the archive's wrapper folder."""
    if matches_exclusion(path, patterns):
        return True
    return bool(wrapper) and path.startswith(f"{wrapper}/") and matches_exclusion(path[len(wrapper) + 1:], patterns)
