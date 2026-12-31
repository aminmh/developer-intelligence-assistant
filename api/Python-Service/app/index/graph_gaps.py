"""Where a revision's code graph is thin, per language, in numbers and warnings.

Spec: @.archcore/graph-gaps/graph-gaps.spec.md, part B. The report is counted from what an indexing run and its references
stage hold already, and kept per source archive like the repository map. A count a producer does not give is ``None``,
never 0. No warning is no proof of a complete graph.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from lsp.file_symbols import FILE_CALL_KINDS as CALL_KINDS

logger = logging.getLogger(__name__)

VERSION = 1
FEW_FILES = 20              # with fewer files, few calls between them say nothing
FEW_CROSS_FILE = 0.10       # checked on nine projects: Flask 0%, spring-petclinic 5%; every other one is above 20%
MANY_UNRESOLVED = 0.10
NEAR_LIMIT = 0.80
MAX_LEADS = 100
# No caller is missing because of these: one says what may come, and an assumed route has its handler.
_NO_GAP = frozenset({"limit_near", "routes_assumed"})
_NO_LIMIT = frozenset({"stopped"})
_writing = threading.Lock()


def language_of(path: Any) -> str | None:
    from projects.structure_profile import _EXT_TO_LANG

    suffix = PurePosixPath(str(path or "")).suffix.lower()
    return "vue" if suffix == ".vue" else _EXT_TO_LANG.get(suffix)


# ── counting ─────────────────────────────────────────────────────────────────

def _calls_of(definitions: Iterable[dict[str, Any]], references: Iterable[dict[str, Any]],
              chunks: Iterable[dict[str, Any]] = ()) -> dict[str, dict[tuple[str, str], bool]]:
    """Language -> each (caller, called definition) of the project once, with whether its two ends are in different files."""
    from index.llamaindex_layer import _flatten_call_values

    where = {record["fqn"].lstrip("\\"): record.get("file") for record in definitions if record.get("fqn")}
    chunks = list(chunks)
    for chunk in chunks:
        if chunk.get("fq_symbol_name"):
            where.setdefault(chunk["fq_symbol_name"].lstrip("\\"), chunk.get("file_path") or chunk.get("file"))
    found: dict[str, dict[tuple[str, str], bool]] = {}

    def add(caller: str, file: Any, target: str) -> None:
        language = language_of(file)
        if language and where.get(target):
            found.setdefault(language, {})[(caller, target)] = PurePosixPath(str(file)) != PurePosixPath(str(where[target]))

    for ref in references:
        if ref.get("kind") in CALL_KINDS and ref.get("to_fqn"):
            owner = str(ref["to_fqn"]).lstrip("\\")
            add(str(ref.get("scope") or f"file:{ref.get('file')}"), ref.get("file"),
                f"{owner}::{ref['to_member']}" if ref.get("to_member") else owner)
    for chunk in chunks:
        file = chunk.get("file_path") or chunk.get("file")
        for target in _flatten_call_values(chunk.get("calls")):
            add(str(chunk.get("fq_symbol_name") or file), file, target.lstrip("\\"))
    return found


def _counted(calls: dict[tuple[str, str], bool]) -> dict[str, Any]:
    return {"calls_resolved": len(calls), "cross_file_share": round(sum(calls.values()) / len(calls), 3) if calls else None}


def measure(produced: Any) -> dict[str, Any]:
    """The report of one producer pass (``index.producer_pass.ProducerPassResult``)."""
    calls = _calls_of(produced.definitions, produced.references, produced.chunks)
    read: dict[str, set[str]] = {}
    sources: dict[str, Any] = {}                    # a language without a status of its own, such as Vue
    for chunk in produced.chunks:
        path = chunk.get("file_path") or chunk.get("file")
        if language_of(path):
            sources.setdefault(language_of(path), chunk.get("producer"))
            read.setdefault(language_of(path), set()).add(path)
    # Only the PHP parser says which calls it saw and could not link.
    unresolved: dict[str, int] = {}
    for ref in produced.references:
        if "unresolved" in ref and ref.get("kind") in CALL_KINDS and language_of(ref.get("file")):
            unresolved[language_of(ref["file"])] = unresolved.get(language_of(ref["file"]), 0) + bool(ref["unresolved"])
    languages = {}
    for language in sorted({*produced.languages, *read}):
        status = produced.languages.get(language) or {}
        imports = produced.imports.get(language) or {}
        languages[language] = {
            "files": status.get("files") or len(read.get(language, ())), "files_read": len(read.get(language, ())),
            "source": status.get("producer") or sources.get(language), "status": status.get("status"), "calls_unresolved": unresolved.get(language), **_counted(calls.get(language, {})),
            "imports": imports.get("total"), "imports_unresolved": imports.get("unresolved"),
            "routes_assumed": 0 if language == "php" else None, "references": None, "max_references": None,
            "limits": list(status.get("limits") or [])}
    return {"version": VERSION, "languages": {name: _warned(entry) for name, entry in languages.items()}}


def with_references(report: dict[str, Any], export: dict[str, Any]) -> dict[str, Any]:
    """``report`` with the counts of a more precise producer: a language server or SCIP. A language it could not read keeps
    the parser's counts."""
    languages = dict(report["languages"])
    calls = _calls_of(export.get("definitions") or [], export.get("references") or [])
    for language, status in (export.get("languages") or {}).items():
        if language not in languages or not isinstance(status, dict) or status.get("status") == "unavailable":
            continue
        entry = {**languages[language], "source": export.get("name") or "lsp", "calls_unresolved": None, **_counted(calls.get(language, {})),
                 "references": status.get("references"), "max_references": status.get("max_references"),
                 "limits": [name for name in languages[language]["limits"] if name.startswith("file_")]
                 + [name for name in status.get("limits_reached") or [] if name not in _NO_LIMIT]}
        languages[language] = _warned(entry)
    return {**report, "languages": languages}


def with_assumed_routes(report: dict[str, Any], records: Iterable[Any]) -> dict[str, Any]:
    """``report`` with the number of route files that were read without knowing how they are loaded."""
    files: dict[str, set[str]] = {}
    for record in records:
        if getattr(record, "load", None) == "assumed" and language_of(record.file) in report["languages"]:
            files.setdefault(language_of(record.file), set()).add(record.file)
    languages = {name: _warned({**entry, "routes_assumed": len(files[name])}) if name in files else entry
                 for name, entry in report["languages"].items()}
    return {**report, "languages": languages}


def _warned(entry: dict[str, Any]) -> dict[str, Any]:
    warnings = []
    if entry["files"] and not entry["files_read"] and entry["status"] != "complete":      # files without any function are read, too
        warnings.append("language_not_read")
    if entry["files_read"] >= FEW_FILES and (entry["cross_file_share"] or 0) < FEW_CROSS_FILE:
        warnings.append("few_cross_file_calls")
    if entry["imports"] and entry["imports_unresolved"] / entry["imports"] > MANY_UNRESOLVED:
        warnings.append("imports_unresolved")
    if entry["routes_assumed"]:
        warnings.append("routes_assumed")
    if entry["limits"]:
        warnings.append("limit_reached")
    elif entry["max_references"] and (entry["references"] or 0) > NEAR_LIMIT * entry["max_references"]:
        warnings.append("limit_near")
    return {**entry, "warnings": warnings}


# ── storing ──────────────────────────────────────────────────────────────────

def _path(archive_sha256: str | None) -> Path | None:
    from agent_tools.repo_map import _SHA256, map_dir

    if not archive_sha256 or not _SHA256.match(archive_sha256):
        return None
    return map_dir() / f"{archive_sha256}.gaps.json"


def store(archive_sha256: str | None, report: dict[str, Any]) -> None:
    target = _path(archive_sha256)
    if target is None or not report.get("languages"):
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    staging.write_text(json.dumps(report), encoding="utf-8")
    os.replace(staging, target)


def load(archive_sha256: str | None) -> dict[str, Any] | None:
    """The stored report; None for a revision that was indexed before there was one."""
    target = _path(archive_sha256)
    try:
        data = json.loads(target.read_text(encoding="utf-8")) if target else None
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("version") == VERSION else None


def remove(archive_sha256: str | None) -> None:
    target = _path(archive_sha256)
    if target:
        target.unlink(missing_ok=True)


def add_references(archive_sha256: str | None, export: dict[str, Any]) -> None:
    """Bring the stored report up to date after the references stage added ``export``. Best effort."""
    try:
        with _writing:
            report = load(archive_sha256)
            if report is not None and export.get("languages"):
                store(archive_sha256, with_references(report, export))
    except Exception:  # noqa: BLE001 — the report describes the graph; the graph stands without it
        logger.warning("Graph gaps were not updated", exc_info=True)


def store_measured(archive_sha256: str | None, report: dict[str, Any] | None, workdir: str) -> None:
    """Store a pass's report, with the assumed route files of the frameworks found in ``workdir``. Best effort."""
    if not report:
        return
    try:
        if "php" in report["languages"]:
            from agent import default_registry
            from agent.core.capability import Capability
            from agent.core.revision import RevisionContext

            context = RevisionContext.from_directory(workdir, archive_sha256)       # its facts were stored a moment ago
            report = with_assumed_routes(report, default_registry().collect(Capability.ROUTE_ANALYSIS, context).records)
    except Exception:  # noqa: BLE001 — without routes the other counts still hold
        logger.warning("Assumed routes were not counted", exc_info=True)
    try:
        store(archive_sha256, report)
    except OSError:
        logger.warning("Graph gaps were not stored", exc_info=True)


# ── reading ──────────────────────────────────────────────────────────────────

GAPS = {
    "language_not_read": "{language} files are not read, so nothing in them is found.",
    "few_cross_file_calls": "Few calls between {language} files are found, so callers in other files can be missing.",
    "imports_unresolved": "Many imports in {language} files lead to no file, so callers behind them can be missing.",
    "limit_reached": "Reading {language} stopped at a limit, so callers can be missing.",
}
NAMES = {"php": "PHP", "typescript": "TypeScript", "javascript": "JavaScript", "vue": "Vue", "python": "Python", "java": "Java", "go": "Go",
         "ruby": "Ruby", "rust": "Rust", "csharp": "C#", "cpp": "C++", "c": "C"}


def explain(reason: str) -> str | None:
    """A ``graph_gap:<language>:<code>`` coverage reason as a sentence; None for any other reason."""
    kind, _, rest = reason.partition(":")
    language, _, code = rest.partition(":")
    return GAPS[code].format(language=NAMES.get(language, language)) if kind == "graph_gap" and code in GAPS else None


def warnings_of(report: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Each warning with the numbers that a sentence about it needs, for the Knowledge Base."""
    keys = ("files", "files_read", "cross_file_share", "imports", "imports_unresolved", "routes_assumed", "references", "max_references", "limits")
    return [{"language": language, "code": code, **{key: entry.get(key) for key in keys}}
            for language, entry in sorted(((report or {}).get("languages") or {}).items()) for code in entry.get("warnings") or []]


LEADS_NOTE = ("Calls seen running that the code graph does not have. They are leads, not errors: a framework calls handlers, "
              "listeners and middleware itself, and a method between two recorded ones may not be recorded.")


def with_leads(report: dict[str, Any] | None, leads: list[dict[str, Any]], relative: Any = lambda path: path) -> dict[str, Any]:
    """The report as the API gives it, with calls seen at runtime that have no static edge."""
    rows = [{**lead, "caller_file": relative(lead.get("caller_file")), "callee_file": relative(lead.get("callee_file"))} for lead in leads[:MAX_LEADS]]
    return {"languages": (report or {}).get("languages"), "warnings": warnings_of(report),
            "runtime_leads": rows, **({"runtime_leads_note": LEADS_NOTE} if rows else {})}


def coverage_reasons(report: dict[str, Any] | None, languages: Iterable[str | None]) -> list[str]:
    """``graph_gap:<language>:<code>`` for each warning of ``languages`` that means something is missing."""
    wanted = set(languages)
    return [f"graph_gap:{row['language']}:{row['code']}" for row in warnings_of(report)
            if row["language"] in wanted and row["code"] not in _NO_GAP]
