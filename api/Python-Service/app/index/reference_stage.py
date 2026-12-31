"""Find a ready revision's precise references in the background: SCIP, then language servers.

Contract: @.archcore/knowledge-base/staged-indexing.spec.md. The revision is usable with the parsers' references; what
is found here is added to its symbol graph. A run ends early when an index job arrives, and a later run goes on from
the stored language-server export within the time its language has left.
"""
from __future__ import annotations

import logging
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from index import graph_gaps
from infra.php_tools import extract_zip_safely
from lsp import jobs as lsp_jobs
from telemetry.snapshot import Snapshot

logger = logging.getLogger(__name__)

# ``kept["worker"]`` after the analyzer worker failed: this process does its work, and it is asked again if that fails.
_WORKER_FAILED = "failed"

# How often a run asks whether to go on. Each time writes the progress, and a language server answers in milliseconds.
ASK_SECONDS = 1.0


class _Ended(Exception):
    """The run must end now: an index job waits, or the stage was stopped."""


class _Control:
    """Passes a run's progress to the registry, and what the registry wants back to the run."""

    def __init__(self, registry: Any, stage: tuple[str, str, str], done: int, total: int):
        self._registry, self._stage = registry, stage
        self._done, self._total = done, total
        self._asked = time.monotonic()
        self.next_step = registry.advance_stage(*stage, done=done, total=total)

    def ask(self) -> bool:
        """Record the progress now; False when the run must end."""
        now = time.monotonic()
        if self.next_step == "continue":
            self.next_step = self._registry.advance_stage(*self._stage, done=self._done, total=self._total,
                                                          seconds=now - self._asked)
        self._asked = now
        return self.next_step == "continue"

    def finished(self) -> None:
        self._done = self._total

    def __call__(self, done: int, total: int) -> bool:
        """Called by the language-server run before each of its requests."""
        if total:
            self._done, self._total = done, total
        return self.ask() if time.monotonic() - self._asked >= ASK_SECONDS else self.next_step == "continue"


# A job on the analyzer worker takes minutes and cannot be stopped. It goes on in its own thread while an index job
# runs here, and the stage's next run takes its result.
_worker_calls: dict[tuple, "_WorkerCall"] = {}
_MAX_WORKER_CALLS = 4


class _WorkerCall(threading.Thread):
    def __init__(self, call: Callable[[], Any]):
        super().__init__(daemon=True)
        self._call, self.result, self.error = call, None, None

    def run(self) -> None:
        try:
            self.result = self._call()
        except Exception as exc:  # noqa: BLE001 — raised again where the result is taken
            self.error = exc


def _on_worker(key: tuple, control: _Control, call: Callable[[], Any]) -> Any:
    running = _worker_calls.get(key)
    if running is None:
        for old in [k for k, v in _worker_calls.items() if not v.is_alive()][:max(0, len(_worker_calls) - _MAX_WORKER_CALLS + 1)]:
            del _worker_calls[old]   # results of stages that were stopped or removed
        running = _worker_calls[key] = _WorkerCall(call)
        running.start()
    while running.is_alive():
        if not control.ask():
            raise _Ended
        running.join(ASK_SECONDS)
    del _worker_calls[key]
    if running.error is not None:
        raise running.error
    return running.result


def find_references(registry: Any, storage: Any, project_id: str, source_ref: str) -> None:
    """Work on one revision's references until they are found, their time is over, an index job waits, or it is stopped."""
    from telemetry.registry import REFERENCES

    stage = (project_id, source_ref, REFERENCES)
    found_some = False
    try:
        row = registry.get(project_id, source_ref)
        snapshot = Snapshot.from_row(project_id, row)
        archive_key = registry.archive_key(project_id, source_ref)
        if not archive_key:
            raise RuntimeError("The revision's source is no longer stored. Index it again.")
        archive = storage.get_snapshot_archive(archive_key)
        identity = {"project_id": project_id, "commit_sha": snapshot.commit_sha, "revision_id": row["revision_id"],
                    "source_archive_sha256": snapshot.source_archive_sha256}
        for left in Path(registry.root).glob("references_*"):
            shutil.rmtree(left, ignore_errors=True)   # source of a run whose process was killed; only one runs at a time
        with tempfile.TemporaryDirectory(prefix="references_", dir=registry.root) as workspace:
            extract_zip_safely(archive, workspace)
            run = _Run(registry, stage, snapshot, identity)
            try:
                run.scip(archive)
                run.language_servers(archive, workspace)
            except _Ended:
                pass
            finally:
                found_some = run.found_some
            run.end()
    except Exception as exc:  # noqa: BLE001 — the revision keeps what it has; the stage is tried again after a pause
        logger.warning("References stopped for project=%s: %s: %s", project_id, type(exc).__name__, str(exc)[:300])
        registry.end_stage(*stage, "failed", error=(str(exc).strip() or type(exc).__name__)[:300], progressed=found_some)


class _Run:
    """One run of the stage. ``kept`` is what the next run must know: each language's outcome and time used."""

    def __init__(self, registry: Any, stage: tuple[str, str, str], snapshot: Snapshot, identity: dict[str, Any]):
        self.registry, self.stage, self.snapshot, self.identity = registry, stage, snapshot, identity
        saved = registry.stage_state(*stage)
        self.kept = {"scip": None, "lsp": {}, "seconds": {}, "worker": None, **saved["detail"]}
        self.control = _Control(registry, stage, saved["done"], saved["total"])
        self.latest = registry.has_newest_references(stage[0], stage[1])
        self.problems: list[str] = []
        self.unavailable: dict[str, list[str]] = {}   # producer -> the languages it could not read in this run
        self.found_some = False

    def scip(self, archive: bytes) -> None:
        """SCIP's symbols for the revision's TS/JS and Python, when the project has a consented analyzer worker."""
        from analyzer_worker.index_jobs import run_scip_job, scip_inventory
        from analyzer_worker.settings import ExternalAnalyzerSettingsStore, effective_worker_target

        if self.kept["scip"] is not None:
            return
        files, languages = scip_inventory(archive)
        target = effective_worker_target(ExternalAnalyzerSettingsStore().get(self.stage[0])) if files else None
        if not target:
            self.kept["scip"] = {}
            self._save()
            return
        try:
            export = _on_worker((*self.stage, "scip"), self.control, lambda: run_scip_job(
                target, archive, files, languages, self.identity["revision_id"], self.identity.get("commit_sha")))
        except _Ended:
            raise
        except Exception as exc:  # noqa: BLE001 — language servers read other languages and still run
            logger.warning("SCIP failed for %s: %s", self.stage[0], exc)
            self.problems.append(f"SCIP: {exc}")
            self.unavailable["scip"] = sorted(languages)
            self._add({})
            return
        self.kept["scip"] = {language: entry.get("status") for language, entry in (export.get("languages") or {}).items()}
        self._add(export)
        self._save()

    def language_servers(self, archive: bytes, workspace: str) -> None:
        languages = [language for language in lsp_jobs.languages_in(workspace) if language not in self.kept["lsp"]]
        if not languages:
            return
        if self.kept["worker"] is None:
            try:
                export = _on_worker((*self.stage, "lsp"), self.control,
                                    lambda: lsp_jobs.worker_export(archive, self.identity, latest=self.latest))
                self.kept["worker"] = export is not None
            except lsp_jobs.WorkerFailed as exc:
                logger.warning("Language servers on the analyzer worker failed for %s; running them here: %s",
                               self.stage[0], exc)
                export, self.kept["worker"] = None, _WORKER_FAILED
            if export is not None:
                self.kept["lsp"].update({language: entry.get("status") for language, entry in export["languages"].items()
                                         if language in languages})
                self._add(export)
                self._save()
                return
            self._save()
        for language in languages:
            if not self.control.ask():
                raise _Ended
            self._language_server(workspace, language)

    def _language_server(self, workspace: str, language: str) -> None:
        """One language in this process. Its time counts once what it found is in the graph: a run whose result
        was lost is repeated in full."""
        spent, started = float(self.kept["seconds"].get(language, 0)), time.monotonic()
        export = lsp_jobs.api_export(workspace, language, self.identity, spent=spent, control=self.control,
                                     latest=self.latest)
        entry = export["languages"].get(language, {})
        self.kept["seconds"][language] = spent + time.monotonic() - started
        ended = self.control.next_step != "continue"
        status = entry.get("status", "unavailable")
        if ended and status == "unavailable":
            raise _Ended   # before it found anything
        if status == "unavailable":
            self.problems.append(f"{language}: {entry.get('reason') or 'the language server is unavailable'}")
            self.unavailable.setdefault("lsp", []).append(language)
            if self.kept["worker"] == _WORKER_FAILED:
                self.kept["worker"] = None   # it may be back when the stage is tried again
        elif status == "complete":
            self.control.finished()
        if status != "unavailable":
            self.kept["lsp"][language] = status
        self._add(export)
        if ended and status != "complete":
            del self.kept["lsp"][language]   # the next run goes on with it
        self._save()
        if ended:
            raise _Ended

    def _add(self, export: dict[str, Any]) -> None:
        """Add an export to the revision's symbol graph, with how completely each producer covered it so far."""
        if self.registry.get(*self.stage[:2]).get("state") != "ready":
            raise _Ended   # being removed
        from inspection.service import InspectionService

        producers = {}
        for name in ("scip", "lsp"):
            languages = {**(self.kept[name] or {}), **dict.fromkeys(self.unavailable.get(name, ()), "unavailable")}
            if languages:
                producers[name] = {"status": lsp_jobs.overall_status({k: {"status": v} for k, v in languages.items()}),
                                   "languages": sorted(languages)}
        replaces_parser = self.kept["lsp"].get("php") == "complete"
        if replaces_parser:
            producers["lsp"]["replaced_parser"] = ["php"]
        InspectionService().add_references(self.snapshot, export, producers, replaces_parser=replaces_parser)
        graph_gaps.add_references(self.snapshot.source_archive_sha256, export)
        self.found_some = self.found_some or bool(export.get("references"))

    def _save(self) -> None:
        self.registry.save_stage_detail(*self.stage, self.kept)

    def end(self) -> None:
        if self.control.next_step == "stop":
            return   # the stage already has its state
        self.control.ask()   # the last count
        if self.control.next_step != "continue":
            self.registry.end_stage(*self.stage, "pending")
        elif self.problems:
            self.registry.end_stage(*self.stage, "failed", error="; ".join(self.problems)[:300], progressed=self.found_some)
        else:
            statuses = [*self.kept["lsp"].values(), *(self.kept["scip"] or {}).values()]
            complete = all(status == "complete" for status in statuses)
            self.registry.end_stage(*self.stage, "complete" if complete else "partial")
