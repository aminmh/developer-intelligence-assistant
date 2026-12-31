"""One indexing pass over every registered chunk producer.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rules 6 and 17-20. Every chunk
producer whose language has inventoried files runs, not only the primary language's. Each output
is validated (one bad record discards it), one producer is kept per file (semantic before syntax,
then native-process, native-in-process, tree-sitter), and every chunk is stamped with its
``language``, ``producer``, ``producer_version`` and ``tier``. Upload, Git snapshot, agent tool and
embedding-rebuild indexing all go through :func:`run_producers`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import importlib
import logging
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from producers.contract import OutputRejected, ProducerSpec, ProducerUnavailable, preferred, validate_records

logger = logging.getLogger("download_jobs")

# Folders no producer indexes; matches the producers' own skip lists.
# What a producer calls a limit of its own; it left files out.
_LIMITS = frozenset({"file_count_limit"})
_SKIP_PARTS = frozenset({".git", "node_modules", "vendor", "__pycache__"})


@dataclass
class ProducerPassResult:
    chunks: list[dict[str, Any]] = field(default_factory=list)
    definitions: list[dict[str, Any]] = field(default_factory=list)
    references: list[dict[str, Any]] = field(default_factory=list)
    languages: dict[str, dict[str, Any]] = field(default_factory=dict)
    producers: list[dict[str, Any]] = field(default_factory=list)
    imports: dict[str, dict[str, int]] = field(default_factory=dict)      # language -> imports of project files, and those not found
    error: str | None = None

    def index(self) -> dict[str, Any]:
        """The symbol export plus per-language status, in the shape the indexers pass along."""
        from index.graph_gaps import measure

        try:
            gaps = measure(self)
        except Exception:  # noqa: BLE001 — a report about the graph never costs the index
            logger.warning("Graph gaps were not counted", exc_info=True)
            gaps = None
        return {"definitions": self.definitions, "references": self.references, "languages": self.languages, "graph_gaps": gaps}


def chunk_producers(registry: Any | None = None) -> list[ProducerSpec]:
    """Every registered producer spec that emits chunks and has an entry point."""
    if registry is None:
        from agent.core.registry import PluginRegistry
        from agent.plugins import register_builtins

        registry = register_builtins(PluginRegistry())
    specs: list[ProducerSpec] = []
    for plugin in registry.languages.values():
        specs.extend(spec for spec in (getattr(plugin, "producers", lambda: [])() or [])
                     if spec.chunks and spec.entry)
    return specs


def _groups(specs: Iterable[ProducerSpec]) -> list[list[ProducerSpec]]:
    """Specs grouped by producer: a producer registered for several languages runs once."""
    grouped: dict[str, list[ProducerSpec]] = {}
    for spec in specs:
        grouped.setdefault(spec.producer, []).append(spec)
    return [grouped[name] for name in sorted(grouped, key=lambda name: (*grouped[name][0].preference(), name))]


def _entry(spec: ProducerSpec):
    module, _, function = spec.entry.partition(":")
    return getattr(importlib.import_module(module), function)


def _path(chunk: dict[str, Any]) -> str | None:
    value = chunk.get("file_path") or chunk.get("file")
    return value if isinstance(value, str) and value else None


def _line_counts(root: Path, paths: Iterable[str], spec: ProducerSpec) -> dict[str, int]:
    """Line counts of the files a producer named that are inventoried source it reads."""
    counts: dict[str, int] = {}
    base = root.resolve()
    for relative in set(paths):
        pure = PurePosixPath(relative)
        if pure.is_absolute() or ".." in pure.parts or _SKIP_PARTS.intersection(pure.parts):
            continue
        if not spec.reads(relative):
            continue
        target = (base / relative)
        try:
            if not target.resolve().is_relative_to(base) or not target.is_file():
                continue
            data = target.read_bytes()
        except OSError:
            continue
        counts[relative] = data.count(b"\n") + 1
    return counts


def _owner_key(chunk: dict[str, Any]) -> tuple[str, str] | None:
    """Ownership is per file and part: a template (markup chunk) and the script of one ``.vue`` file
    can come from different producers, because ``ts-facts`` reads only script blocks."""
    path = _path(chunk)
    if path is None:
        return None
    return path, "markup" if chunk.get("origin") == "markup" else "code"


def _language_of(path: str, group: list[ProducerSpec], suffixes: dict[str, str]) -> str:
    suffix = PurePosixPath(path).suffix.lower()
    language = suffixes.get(suffix)
    languages = {spec.language for spec in group}
    if language in languages:
        return language
    return group[0].language


def run_producers(workdir: str, *, strict: bool = False, registry: Any | None = None) -> ProducerPassResult:
    """Run every chunk producer whose language has files in ``workdir``.

    ``strict`` (Git snapshots) lets a native-process producer's failure raise, as the PHP CLI
    always did there; otherwise a failing producer is recorded and the others continue
    (failure rule 2).
    """
    from index.indexing_service import definitions_from_chunks
    from projects.structure_profile import _EXT_TO_LANG, language_census

    root = Path(workdir)
    census = language_census(workdir)
    present = {str(row.get("language")): int(row.get("files") or 0)
               for row in census.get("languages") or [] if row.get("files")}
    result = ProducerPassResult()
    owners: dict[tuple[str, str], ProducerSpec] = {}
    outputs: list[tuple[list[ProducerSpec], dict[str, Any], list[dict[str, Any]]]] = []
    covered: set[str] = set()
    for group in _groups(chunk_producers(registry)):
        languages = sorted({spec.language for spec in group} & set(present))
        if not languages:
            continue
        lead = group[0]
        covered.update(languages)
        status = {"producer": lead.producer, "version": lead.version, "tier": lead.tier, "kind": lead.kind}
        try:
            output = _entry(lead)(workdir, strict=strict) or {}
        except Exception as exc:  # noqa: BLE001 — one producer's failure never stops the others
            if strict and lead.kind == "native-process" and not isinstance(exc, ProducerUnavailable):
                raise
            logger.warning("Producer %s failed: %s", lead.producer, exc)
            reason = f"{lead.producer} failed: {str(exc)[:240]}"
            outputs.append((group, {"error": reason}, []))
            result.producers.append({**status, "languages": languages, "status": "failed", "reason": reason})
            continue
        chunks = [chunk for chunk in output.get("chunks") or [] if isinstance(chunk, dict)]
        try:
            chunks = list(validate_records(lead, lead.schemas[0], chunks,
                                           line_counts=_line_counts(root, filter(None, map(_path, chunks)), lead)))
        except OutputRejected as exc:
            logger.warning("Producer %s output rejected: %s", lead.producer, exc)
            reason = exc.rejection.as_dict()["reason"]
            outputs.append((group, {"error": reason}, []))
            result.producers.append({**status, "languages": languages, "status": "rejected", "reason": reason})
            continue
        outputs.append((group, output, chunks))
        result.producers.append({**status, "languages": languages,
                                 "status": "partial" if output.get("coverage") == "partial" or output.get("error")
                                 else "complete", "chunks": len(chunks),
                                 **({"reason": str(output["coverage_reason"])[:300]} if output.get("coverage_reason") else {})})
        for chunk in chunks:
            key = _owner_key(chunk)
            if key is not None:
                owner = owners.get(key)
                owners[key] = preferred([lead, owner]) if owner is not None else lead

    for group, output, chunks in outputs:
        lead = group[0]
        kept = [chunk for chunk in chunks if owners.get(_owner_key(chunk) or ("", "")) is lead]
        for chunk in kept:
            chunk.setdefault("language", _language_of(_path(chunk) or "", group, _EXT_TO_LANG))
            chunk["producer"] = lead.producer
            chunk["producer_version"] = lead.version
            chunk["tier"] = lead.tier
            if chunk.get("metric_schema") and lead.metric_profile:
                chunk["metric_profile"] = lead.metric_profile
                chunk["metric_fields"] = list(lead.metric_fields)
        result.chunks.extend(kept)
        exported = output.get("symbol_index") or {}
        definitions = list(exported.get("definitions") or []) or definitions_from_chunks(kept)
        result.definitions.extend(definitions)
        result.references.extend(exported.get("references") or [])
        result.imports.update(output.get("local_imports") or {})
        languages = sorted({spec.language for spec in group} & set(present))
        files_by_language: dict[str, set[str]] = {}
        for chunk in kept:
            files_by_language.setdefault(str(chunk.get("language")), set()).add(_path(chunk) or "")
        malformed = output.get("malformed_files") or []
        unsupported = output.get("unsupported_constructs") or []
        for language in languages:
            earlier = result.languages.get(language)
            if earlier is not None and earlier.get("chunked"):
                # A preferred producer (outputs are in preference order) already chunked this
                # language; this one only filled parts of its files, such as Vue templates.
                continue
            failed = present[language] if output.get("error") and not kept else sum(
                1 for path in malformed if _EXT_TO_LANG.get(PurePosixPath(str(path)).suffix.lower()) == language)
            result.languages[language] = {
                "files": present[language], "producer": lead.producer, "version": lead.version, "tier": lead.tier,
                "chunked": len(files_by_language.get(language, ())), "failed": failed,
                "unsupported": sum(1 for item in unsupported if not isinstance(item, dict) or not item.get("file")
                                   or _EXT_TO_LANG.get(PurePosixPath(str(item["file"])).suffix.lower()) == language),
                "limits": sorted({str(item.get("construct") or item.get("reason")) for item in unsupported if isinstance(item, dict)} & _LIMITS),
                "status": "failed" if output.get("error") and not kept
                else "partial" if failed or output.get("coverage") == "partial" else "complete",
                **({"reason": str(output["error"])[:300]} if output.get("error")
                   else {"reason": str(output["coverage_reason"])[:300]} if output.get("coverage_reason") else {}),
            }
    for language, files in present.items():
        if language not in covered:
            result.languages[language] = {"files": files, "producer": None, "chunked": 0, "failed": 0,
                                          "unsupported": files, "status": "unsupported",
                                          "reason": f"No registered producer reads {language}."}
    if not result.chunks:
        reasons = [row["reason"] for row in result.producers if row.get("reason")]
        reasons += [row["reason"] for row in result.languages.values() if row.get("status") == "unsupported"]
        result.error = ("; ".join(reasons)[:500] if reasons else
                        "No indexable source was found. Upload a ZIP containing project source "
                        "outside dependency and generated directories.")
    return result
