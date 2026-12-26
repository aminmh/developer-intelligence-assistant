"""The source files of an indexed archive that a scan may read, with its limits and file-level findings."""
from __future__ import annotations

import ast
from collections import Counter
from hashlib import sha256
import io
from pathlib import Path
import zipfile

from infra.source_archive import (
    LANGUAGE_BY_SUFFIX, MAX_ARCHIVE_BYTES, MAX_ARCHIVE_ENTRIES, MAX_FILES, MAX_FILE_BYTES, MAX_SCAN_BYTES,
    is_excluded_source_path, safe_archive_path,
)

MAX_FINDINGS = 500
NON_SOURCE_SUFFIXES = {".md", ".json", ".json5", ".yaml", ".yml", ".toml", ".xml", ".txt",
                       ".csv", ".lock", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp",
                       ".woff", ".woff2", ".ttf", ".ico", ".pdf", ".map", ".zip", ".gz",
                       ".br", ".wasm", ".bin", ".mp4", ".mp3", ".mov", ".sqlite", ".db",
                       ".pem", ".key", ".log", ".out", ".tmp", ".temp", ".cache",
                       ".gradle", ".class", ".jar", ".war", ".ear", ".pyc", ".pyo",
                       ".tsbuildinfo", ".o", ".so", ".dylib", ".dll", ".exe"}


class AssessmentError(ValueError):
    """A scan of indexed source could not run; the message is safe to show and says what to do."""


def _archive_wrapper(entries: list[zipfile.ZipInfo]) -> str:
    """The wrapper folder(s) above the project, by the rule the evidence inventory and agent tools use."""
    from inspection.evidence_files import wrapper_of

    paths = [path for entry in entries if not entry.is_dir() for path in [safe_archive_path(entry.filename)] if path]
    return wrapper_of(paths)


def inventory_archive(archive_data: bytes, exclusion_patterns: list[str] | None = None) -> tuple[dict[str, int], list[dict], list[str], dict[str, int], list[dict]]:
    from infra.exclusions import matches_exclusion_in_archive, normalize_exclusion_patterns

    if not archive_data or len(archive_data) > MAX_ARCHIVE_BYTES:
        raise AssessmentError("The indexed source archive is empty or exceeds the assessment limit.")
    patterns = normalize_exclusion_patterns(exclusion_patterns or [])
    languages: Counter[str] = Counter()
    unsupported_extensions: Counter[str] = Counter()
    findings: list[dict] = []
    inventory: list[str] = []
    scanned_bytes = 0
    scanned_files = 0
    skipped_files = 0
    excluded_files = 0
    user_excluded_files = 0
    supported_files = 0
    analyzer_failures: list[dict] = []
    try:
        with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ARCHIVE_ENTRIES:
                raise AssessmentError("The indexed source archive exceeds assessment limits.")
            wrapper = _archive_wrapper(entries) if patterns else ""
            for entry in entries:
                relative = safe_archive_path(entry.filename.rstrip("/"))
                if not relative or entry.is_dir():
                    continue
                suffix = Path(relative).suffix.lower()
                language = LANGUAGE_BY_SUFFIX.get(suffix)
                if language and is_excluded_source_path(relative):
                    excluded_files += 1
                    continue
                source_like = bool(language) or bool(suffix and suffix not in NON_SOURCE_SUFFIXES)
                if source_like and matches_exclusion_in_archive(relative, patterns, wrapper):
                    user_excluded_files += 1
                    continue
                if not language:
                    if suffix and suffix not in NON_SOURCE_SUFFIXES:
                        unsupported_extensions[suffix] += 1
                    continue
                if supported_files >= MAX_FILES:
                    raise AssessmentError("The indexed source archive exceeds assessment limits.")
                supported_files += 1
                languages[language] += 1
                if entry.file_size > MAX_FILE_BYTES or scanned_bytes + entry.file_size > MAX_SCAN_BYTES:
                    skipped_files += 1
                    continue
                source = archive.read(entry).decode("utf-8", errors="replace")
                scanned_bytes += entry.file_size
                scanned_files += 1
                inventory.append(relative)
                lines = source.splitlines()
                if language == "python":
                    try:
                        ast.parse(source, filename=relative)
                    except SyntaxError as exc:
                        findings.append(file_finding(relative, exc.lineno or 1, "python-syntax-error", "reliability", "Python source has a syntax error."))
                    except RecursionError:
                        if not any(item["name"] == "python-ast" for item in analyzer_failures):
                            analyzer_failures.append({"name": "python-ast", "reason": "A file exceeded the parser recursion limit."})
                measures = {
                    "large-file": (len(lines) > 800, "maintainability", f"File contains {len(lines)} lines; review responsibility boundaries."),
                    "long-lines": (sum(1 for line in lines if len(line) > 160) > 10, "clean_code", "File contains more than ten lines over 160 characters."),
                }
                for rule, (matched, category, message) in measures.items():
                    if matched:
                        findings.append(file_finding(relative, 1, rule, category, message))
                if len(findings) >= MAX_FINDINGS:
                    break
    except AssessmentError:
        raise
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        raise AssessmentError("The indexed source archive could not be read safely.") from exc
    unsupported_file_count = sum(unsupported_extensions.values())
    unsupported_extensions = dict(unsupported_extensions.most_common(100))
    scan_stats = {"detected_files": supported_files + unsupported_file_count + user_excluded_files,
                  "supported_files": supported_files, "scanned_files": scanned_files,
                  "skipped_files": skipped_files, "excluded_files": excluded_files,
                  "user_excluded_files": user_excluded_files,
                  "scanned_bytes": scanned_bytes}
    scan_stats["unsupported_extensions"] = dict(sorted(unsupported_extensions.items()))
    return dict(sorted(languages.items())), findings[:MAX_FINDINGS], inventory, scan_stats, analyzer_failures


def file_finding(file: str, line: int, rule: str, category: str, message: str, offset: int = 0) -> dict:
    identifier = "ev_" + sha256(f"{file}:{line}:{rule}:{offset}".encode()).hexdigest()[:16]
    return {"evidence_id": identifier, "kind": "finding", "category": category, "rule": rule,
            "file": file[:300], "line": line, "message": message[:240]}
