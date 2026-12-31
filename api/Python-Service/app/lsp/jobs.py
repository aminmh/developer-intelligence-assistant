"""LSP indexing jobs for one revision: on the analyzer worker or in the API process.

Where it runs (external-analyzer spec 32a-32c; decision in
@.archcore/agent-tools/language-servers-feed-the-symbol-graph-at-index-time.adr.md):
the analyzer worker when the project has one with source-transfer consent, else the
API process; when both fail, the parser's export stands.

`run_lsp` is the worker's entry point (it extracts a source bundle and indexes it);
`index_directory` indexes an already-extracted tree. `index.reference_stage` runs them for a
revision that is already usable and adds what they find to its symbol graph.
"""

from __future__ import annotations

import io
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

ORIGIN = "lsp"


class WorkerFailed(RuntimeError):
    """The project's analyzer worker could not be reached or gave no result. It may answer the next time."""


def _registry(registry: Any = None) -> Any:
    if registry is not None:
        return registry
    from lsp import registry as live

    return live


def language_extensions(registry: Any = None) -> Dict[str, List[str]]:
    """Index-enabled languages and the file suffixes their adapters read."""
    reg = _registry(registry)
    found: Dict[str, List[str]] = {}
    for language in reg.index_languages():
        try:
            extensions = list(getattr(reg.adapter(language), "extensions", []) or [])
        except Exception:  # noqa: BLE001 - a broken adapter is reported by index_workspace
            extensions = []
        if extensions:
            found[language] = [e.lower() for e in extensions]
    return found


def index_directory(root: str, languages: Optional[List[str]] = None, registry: Any = None,
                    previous: Optional[Dict[str, Any]] = None, **run: Any) -> Dict[str, Any]:
    """Index an extracted tree for every index-enabled language. Never raises.

    ``run`` holds ``spent`` and ``control`` for a run that can be stopped (``lsp.indexer.index_workspace``).

    ``previous`` is a stored export (``lsp.export_store``) whose per-language state the
    driver reuses for unchanged files (clauses 37d-37f).
    Returns ``{name, origin, status, languages: {lang: {status, reason?, ...}},
    definitions, references, truncated, reuse: {lang: state}}``; status is complete, partial or unavailable.
    """
    reg = _registry(registry)
    wanted = languages if languages is not None else reg.index_languages()
    result: Dict[str, Any] = {"name": "lsp", "origin": ORIGIN, "languages": {}, "definitions": [],
                              "references": [], "truncated": False, "reuse": {}}
    earlier = (previous or {}).get("languages") or {}
    for language in wanted:
        try:
            if isinstance(earlier.get(language), dict):
                out = reg.index_workspace(language, root, previous=earlier[language], **run)
            else:
                out = reg.index_workspace(language, root, **run)
        except Exception as exc:  # noqa: BLE001 - index_workspace should not raise; stay safe
            out = {"status": "unavailable", "reason": f"LSP indexing failed: {exc}"[:300],
                   "definitions": [], "references": []}
        entry = {"status": out.get("status", "unavailable")}
        if out.get("reason"):
            entry["reason"] = str(out["reason"])[:300]
        if out.get("limits_reached"):
            entry["limits_reached"] = list(out["limits_reached"])[:10]
        entry["definitions"] = len(out.get("definitions") or [])
        entry["references"] = len(out.get("references") or [])
        if out.get("max_references"):
            entry["max_references"] = out["max_references"]
        result["languages"][language] = entry
        result["definitions"] += out.get("definitions") or []
        result["references"] += out.get("references") or []
        result["truncated"] = result["truncated"] or bool(out.get("truncated"))
        if isinstance(out.get("reuse"), dict):
            result["reuse"][language] = out["reuse"]
    result["status"] = overall_status(result["languages"])
    return result


def overall_status(languages: Dict[str, Dict[str, Any]]) -> str:
    statuses = {entry.get("status") for entry in languages.values()}
    if not statuses or statuses == {"unavailable"}:
        return "unavailable"
    return "complete" if statuses == {"complete"} else "partial"


def run_lsp(archive_data: bytes, files: List[str], languages: Dict[str, int], registry: Any = None,
            previous: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Worker entry point: extract the selected revision files and index them. Never raises.

    ``previous`` is the per-language reuse state the API sent from its stored export (clause 37d).
    """
    from infra.source_archive import MAX_FILE_BYTES, safe_archive_path

    selected = set(files)
    wanted = [lang for lang, count in languages.items() if count and lang in language_extensions(registry)]
    if not wanted:
        return {"name": "lsp", "origin": ORIGIN, "status": "unavailable", "languages": {},
                "definitions": [], "references": [], "truncated": False,
                "reason": "No requested language has LSP indexing enabled on this worker."}
    with tempfile.TemporaryDirectory(prefix="lsp-source-") as root:
        try:
            with zipfile.ZipFile(io.BytesIO(archive_data)) as archive:
                for member in archive.infolist():
                    relative = safe_archive_path(member.filename)
                    if relative not in selected or member.is_dir() or member.file_size > MAX_FILE_BYTES:
                        continue
                    target = Path(root, relative)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(archive.read(member))
        except (zipfile.BadZipFile, OSError, ValueError) as exc:
            return {"name": "lsp", "origin": ORIGIN, "status": "unavailable", "languages": {},
                    "definitions": [], "references": [], "truncated": False,
                    "reason": f"Source archive could not be read: {exc}"[:300]}
        if previous:
            return index_directory(root, wanted, registry, previous={"languages": previous})
        return index_directory(root, wanted, registry)


def _on_worker(zip_data: bytes, extensions: Dict[str, List[str]], identity: Dict[str, Any],
               previous: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """The worker's LSP export, or None when the project has no consented worker. Raises ``WorkerFailed``.

    The stored export's per-language state goes with the job, so the worker reuses it too.
    """
    from analyzer_worker.index_jobs import lsp_inventory, run_lsp_job
    from analyzer_worker.settings import ExternalAnalyzerSettingsStore, effective_worker_target

    try:
        files, languages = lsp_inventory(zip_data, extensions)
        if not files:
            return None
        target = effective_worker_target(ExternalAnalyzerSettingsStore().get(identity["project_id"]))
        if not target:
            return None
        state = {language: {k: entry[k] for k in ("files", "queried", "slow", "references", "server") if k in entry}
                 for language, entry in ((previous or {}).get("languages") or {}).items()
                 if language in languages and isinstance(entry, dict)}
        export = run_lsp_job(target, zip_data, files, languages, identity["revision_id"], identity.get("commit_sha"),
                             previous=state or None)
    except Exception as exc:  # noqa: BLE001 - the caller falls back to the API process
        raise WorkerFailed(str(exc).strip() or type(exc).__name__) from exc
    if export.get("status") == "unavailable":
        raise WorkerFailed(str(export.get("reason") or "the language servers there are unavailable"))
    export["where"] = "worker"
    return export


def previous_state(identity: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The stored export this revision's runs build on, if any (clause 37d)."""
    from lsp.export_store import previous_export

    try:
        return previous_export(identity.get("project_id"), identity.get("source_archive_sha256"))
    except Exception:  # noqa: BLE001 - a missing or unreadable store costs a full run
        return None


def former_references(parsed: List[Dict[str, Any]], identity: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """The references that chunk texts named while language servers still ran before the embeddings, else None.

    An unchanged chunk keeps its embedding from then; without this, the first index after the update embeds every
    chunk with such a reference again, which takes hours on a CPU.
    """
    languages = (previous_state(identity) or {}).get("languages") or {}
    if not languages:
        return None
    complete = all(entry.get("status") == "complete" for entry in languages.values())
    return [*(r for r in parsed if not (complete and r.get("origin") == "php-parser")),
            *(r for entry in languages.values() for r in entry.get("references") or [])]


def _store(identity: Dict[str, Any], export: Dict[str, Any], latest: bool) -> None:
    """Keep the run's reuse state for the next run or revision (clause 37c). Best-effort."""
    import logging

    if export.get("status") == "unavailable":
        return
    from lsp.export_store import store_export

    try:
        store_export(identity.get("source_archive_sha256"), identity, export, latest=latest)
    except Exception as exc:  # noqa: BLE001 - the next run is a full one
        logging.getLogger(__name__).warning("LSP export not stored: %s", exc)


def languages_in(workdir: str, registry: Any = None) -> List[str]:
    """Index-enabled languages with a source file in the tree; dependency trees do not count."""
    from projects.structure_profile import _SKIP_DIR_NAMES

    extensions = language_extensions(registry)
    skip = {d.lower() for d in _SKIP_DIR_NAMES}
    present = {path.suffix.lower() for path in Path(workdir).rglob("*")
               if path.is_file() and not skip.intersection(p.lower() for p in path.relative_to(workdir).parts)
               } if extensions else set()
    return [language for language, suffixes in extensions.items() if present.intersection(suffixes)]


def worker_export(zip_data: bytes, identity: Dict[str, Any], *, latest: bool = True) -> Optional[Dict[str, Any]]:
    """The revision's export from the project's consented analyzer worker; None when it has none (external-analyzer
    spec 32a-32b). Raises ``WorkerFailed`` when it has one that gave no result."""
    extensions = language_extensions()
    if not extensions:
        return None
    export = _on_worker(zip_data, extensions, identity, previous_state(identity))
    if export is None:
        return None
    _store(identity, export, latest)
    return export


def api_export(workdir: str, language: str, identity: Dict[str, Any], *, spent: float = 0.0, control: Any = None,
               latest: bool = True) -> Dict[str, Any]:
    """One language's export from a run in this process, which ``control`` can stop (see ``lsp.indexer``)."""
    export = index_directory(workdir, [language], previous=previous_state(identity), spent=spent, control=control)
    _store(identity, export, latest)
    return export
