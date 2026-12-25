"""Limits and path rules for reading the immutable source archive of a revision."""
from __future__ import annotations

from pathlib import PurePosixPath

# Indexed revisions may include dependency and build artifacts that make the
# immutable ZIP larger than the model/scanner input. Keep archive loading
# bounded while retaining the stricter per-file and total-source scan limits.
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_FILES = 20_000
MAX_ARCHIVE_ENTRIES = MAX_FILES * 5
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_SCAN_BYTES = 48 * 1024 * 1024

LANGUAGE_BY_SUFFIX = {
    ".py": "python", ".pyi": "python", ".js": "javascript", ".jsx": "javascript",
    ".mjs": "javascript", ".cjs": "javascript", ".ts": "typescript", ".tsx": "typescript",
    ".php": "php", ".java": "java", ".kt": "kotlin", ".kts": "kotlin",
    ".go": "go", ".rs": "rust", ".rb": "ruby", ".cs": "csharp", ".c": "c",
    ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".hpp": "cpp", ".swift": "swift",
    ".scala": "scala", ".sh": "shell", ".bash": "shell", ".sql": "sql",
    ".html": "html", ".htm": "html", ".css": "css", ".scss": "css",
    ".vue": "vue", ".svelte": "svelte", ".dart": "dart", ".ex": "elixir",
    ".exs": "elixir", ".lua": "lua", ".r": "r", ".pl": "perl", ".erl": "erlang",
    ".clj": "clojure", ".cljs": "clojure", ".tf": "hcl", ".hcl": "hcl",
    ".m": "objective-c", ".mm": "objective-c",
}

# Exclude generated and operational artifacts by path segment instead of
# assuming that application code lives under a particular source directory.
EXCLUDED_SOURCE_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "vendor", "bower_components",
    "dist", "build", "out", "target", "bin", "obj", "coverage", ".coverage",
    "__pycache__", "__pypackages__", "site-packages", "venv", ".venv", "pods",
    "carthage", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".nox",
    ".cache", ".next", ".nuxt", ".output", ".angular", ".turbo", ".svelte-kit",
    ".vite", ".parcel-cache",
    "tmp", "temp", "generated", "gen", "docs", "examples",
    "fixtures", "samples",
}
GENERATED_SOURCE_NAMES = (".min.js", ".min.css", ".generated.", ".g.cs", ".g.dart", ".pb.go")


def safe_archive_path(name: str) -> str | None:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name or not path.parts:
        return None
    return path.as_posix()


def is_excluded_source_path(relative: str) -> bool:
    path = PurePosixPath(relative)
    directories = [part.lower() for part in path.parts[:-1]]
    if any(part in EXCLUDED_SOURCE_DIRS for part in directories):
        return True
    for index, part in enumerate(directories):
        parent = directories[index - 1] if index else ""
        if part in {"cache", "caches"} and (index == 0 or parent in {"storage", "framework", "var", "tmp", "temp", "bootstrap"}):
            return True
        if part in {"log", "logs"} and (index == 0 or parent in {"storage", "var", "tmp", "temp"}):
            return True
    if any(directories[index:index + 2] == ["storage", "framework"] for index in range(len(directories) - 1)):
        return True
    filename = path.name.lower()
    if filename in {"build.gradle.kts", "settings.gradle.kts"}:
        return True
    return any(marker in filename for marker in GENERATED_SOURCE_NAMES)


_TEST_DIRS = {"test", "tests", "spec", "specs"}


def analysable(path: str) -> bool:
    """A PHP source file worth tracing: not vendored, not a test."""
    parts = [part.lower() for part in PurePosixPath(path).parts[:-1]]
    return path.lower().endswith(".php") and not is_excluded_source_path(path) and not _TEST_DIRS & set(parts)
