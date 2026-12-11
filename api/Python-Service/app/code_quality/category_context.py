"""Select bounded, revision-pinned source excerpts for every quality category.

Excerpts are anchored on indexed chunks chosen from producer metrics and fact sites, never from
keywords in source text (spec @.archcore/code-quality/language-fact-producers.spec.md, rule 1):

- security: the unit holding the most call or input sites a reachability model matches;
- clean_code: the largest class (else the largest unit);
- maintainability: the unit with the highest cyclomatic complexity;
- reliability: the unit that throws the most exception types;
- performance: the unit with the deepest nesting.

Without chunks, or when no chunk carries the signal, a category falls back to the start of the
first assessed file and the summary says so.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import PurePosixPath
from typing import Any, Callable, Iterable
import zipfile
from io import BytesIO

from telemetry.snapshot import validate_project_id, validate_revision_id

MAX_EXCERPT_CHARS = 1_200
WINDOW_LINES = 28
CONTEXT_RULE = "local-category-context-2"
CATEGORIES = ("security", "clean_code", "maintainability", "reliability", "performance")


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _signals(sites: list[dict[str, Any]] | None, models: Iterable[Any]) -> dict[str, Callable[[dict[str, Any]], int]]:
    """Per category, a chunk's score; 0 means the chunk carries no signal for it."""
    from code_quality.flow_tracing import _matches, _norm

    modelled: dict[str, int] = {}
    by_language: dict[str, list[dict[str, Any]]] = {}
    for model in models or ():
        by_language.setdefault(str(model.language), []).append(model.match_dict())
    for site in sites or []:
        if site.get("scope") and any(_matches(match, site) for match in by_language.get(str(site.get("language")), ())):
            key = _norm(site["scope"])
            modelled[key] = modelled.get(key, 0) + 1
    return {
        "security": lambda chunk: modelled.get(_norm(chunk.get("fq_symbol_name")), 0),
        "clean_code": lambda chunk: _int(chunk.get("loc")) * (2 if chunk.get("node_type") == "class" else 1),
        "maintainability": lambda chunk: max(0, _int(chunk.get("cyclomatic")) - 1),
        "reliability": lambda chunk: len(chunk.get("throws") or []),
        "performance": lambda chunk: _int(chunk.get("max_nesting")),
    }


def _safe_path(value: Any) -> str | None:
    if not isinstance(value, str) or not value or len(value) > 300 or "\\" in value:
        return None
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts:
        return None
    return path.as_posix()


def _excerpt(lines: list[str], anchor: int) -> tuple[int, str]:
    start = max(0, anchor - WINDOW_LINES // 4)
    end = min(len(lines), start + WINDOW_LINES)
    start = max(0, end - WINDOW_LINES)
    while start < end and not lines[start].strip():
        start += 1
    text = "\n".join(lines[start:end]).rstrip()
    while len(text) > MAX_EXCERPT_CHARS and end - start > 1:
        if end - anchor > anchor - start and end > anchor + 1:
            end -= 1
        else:
            start += 1
        text = "\n".join(lines[start:end]).rstrip()
    text = text[:MAX_EXCERPT_CHARS]
    return start + 1, text


def build_category_context(
    project_id: str,
    revision_id: str,
    archive_data: bytes,
    business_files: list[str],
    categories: Iterable[str],
    *,
    max_file_bytes: int,
    max_scan_bytes: int,
    chunks: Iterable[dict[str, Any]] = (),
    sites: list[dict[str, Any]] | None = None,
    models: Iterable[Any] = (),
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Choose one useful excerpt per requested category without treating it as a finding."""
    validate_project_id(project_id)
    validate_revision_id(revision_id)
    requested = list(dict.fromkeys(category for category in categories if category in CATEGORIES))
    allowed = {path for item in business_files if (path := _safe_path(item)) is not None}
    signals = _signals(sites, models)
    units = [chunk for chunk in chunks if (_safe_path(chunk.get("file_path") or chunk.get("file")) in allowed)
             and _int(chunk.get("start_line")) > 0]
    # category -> (score, file, anchor line); the anchor is the chunk's first line.
    anchors: dict[str, tuple[int, str, int]] = {}
    for category in requested:
        scored = [(signals[category](chunk), str(chunk.get("file_path") or chunk.get("file")), _int(chunk.get("start_line")))
                  for chunk in units]
        scored = [row for row in scored if row[0] > 0]
        if scored:
            anchors[category] = min(scored, key=lambda row: (-row[0], row[1], row[2]))
    fallback_file = min(allowed) if allowed else None
    best: dict[str, tuple[int, str, int, str]] = {}
    scanned_files = 0
    scanned_bytes = 0
    fallbacks = 0
    if archive_data and allowed:
        try:
            with zipfile.ZipFile(BytesIO(archive_data)) as archive:
                entries = {info.filename: info for info in archive.infolist() if not info.is_dir()}
                texts: dict[str, list[str] | None] = {}

                def lines_of(file: str) -> list[str] | None:
                    nonlocal scanned_files, scanned_bytes
                    if file not in texts:
                        info = entries.get(file)
                        if info is None or info.file_size > max_file_bytes or scanned_bytes + info.file_size > max_scan_bytes:
                            texts[file] = None
                        else:
                            texts[file] = archive.read(info).decode("utf-8", errors="replace").splitlines()
                            scanned_files += 1
                            scanned_bytes += info.file_size
                    return texts[file]

                for category in requested:
                    score, file, line = anchors.get(category, (0, fallback_file or "", 0))
                    lines = lines_of(file) if file else None
                    if not lines:
                        continue
                    if not score:
                        fallbacks += 1
                        line = next((index for index, row in enumerate(lines, 1) if row.strip()), 1)
                    excerpt_line, snippet = _excerpt(lines, max(0, min(line, len(lines)) - 1))
                    if snippet.strip():
                        best[category] = (score, file, excerpt_line, snippet)
        except (OSError, ValueError, zipfile.BadZipFile):
            best.clear()

    evidence = []
    for category in requested:
        candidate = best.get(category)
        if not candidate:
            continue
        _, file, line, snippet = candidate
        digest = sha256(f"{category}:{file}:{line}:{snippet}".encode("utf-8")).hexdigest()
        evidence_id = "ev_" + sha256(
            f"{project_id}:{revision_id}:{CONTEXT_RULE}:{digest}".encode("utf-8")
        ).hexdigest()[:16]
        evidence.append({
            "evidence_id": evidence_id,
            "kind": "semantic_context",
            "category": category,
            "rule": CONTEXT_RULE,
            "file": file,
            "line": line,
            "message": f"Revision-pinned {category.replace('_', ' ')} source sample; context for scoring, not a finding.",
            "context_snippet": snippet,
        })

    counts = {category: sum(1 for row in evidence if row["category"] == category)
              for category in CATEGORIES}
    return ({
        "status": "available" if len(evidence) == len(requested) else "partial" if evidence else "unavailable",
        "source": "revision-source-archive",
        "excerpt_count": len(evidence),
        "categories": counts,
        "scanned_files": scanned_files,
        "scanned_bytes": scanned_bytes,
        "anchored_on_chunks": len(evidence) - fallbacks if len(evidence) >= fallbacks else 0,
        "reason": ("Source excerpts are representative review context, not findings; static samples do not establish runtime behavior."
                   + (f" {fallbacks} categor{'y' if fallbacks == 1 else 'ies'} had no producer signal in the indexed chunks "
                      "and show the start of the first assessed file." if fallbacks else "")),
    }, evidence)
