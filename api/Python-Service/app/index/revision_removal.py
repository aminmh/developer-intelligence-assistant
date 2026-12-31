"""Remove the data owned by one immutable source revision.

Spec: @.archcore/code-quality/revision-removal.spec.md. The core removes the archive, index and stored spans; a
feature registers what it stores per revision with ``remove_with_revision`` in its entry file.
"""
from __future__ import annotations

import fcntl
import re
import threading
import time
from typing import Any, Callable
from urllib.error import HTTPError, URLError

from telemetry.registry import default_registry
from telemetry.snapshot import Snapshot, source_reference, ui_graph_collection


class RevisionBusy(RuntimeError):
    pass


class RevisionStorageUnavailable(RuntimeError):
    pass


# module -> removes that module's data of (project ID, revision ID).
_removers: dict[str, Callable[[str, str], Any]] = {}


def remove_with_revision(module: str, remove: Callable[[str, str], Any]) -> None:
    """Call ``remove(project_id, revision_id)`` while a revision is removed.

    If it raises, the revision stays listed as ``deleting`` and the whole removal is retried, so it must accept
    data that is already gone.
    """
    _removers[module] = remove


# How long a removal waits for the index worker to stop this revision's own job.
WORKER_STOP_WAIT_SECONDS = 60


def _take_worker_lock(registry, project_id: str, reference: str, handle, *,
                      wait: float = WORKER_STOP_WAIT_SECONDS, sleep=time.sleep) -> bool:
    """Make sure no index job is working on this revision; True when the worker lock is held.

    The worker lock is global, so it is held for as long as any project's job runs. Removal only needs
    it to keep a job off this revision:

    * lock free: take it;
    * another revision's job holds it: that job never touches this revision's data, and while it holds
      the lock no job for this revision can start, so removal goes on without the lock (False);
    * this revision's own job or stage holds it: cancel it (it stops between batches) and wait for the lock.
    """
    def free() -> bool:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    if free():
        return True
    running = registry.running_jobs()
    if running and (project_id, reference) not in running:
        return False
    registry.cancel_index(project_id, reference)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if free():
            return True
        sleep(0.5)
    raise RevisionBusy("The indexing job for this revision is stopping. Retry in a minute.")


def remove_revision(project_id: str, revision_id: str) -> bool:
    from index.embedding_rebuild import _locks, _locks_guard
    from index.llamaindex_layer import CodePropertyGraph
    from index.storage import RAG_UPLOADS_PREFIX, storage
    from qdrant_client import models

    registry = default_registry()
    item = registry.get_by_revision_id(project_id, revision_id)
    if item is None:
        return False
    reference = source_reference(item)
    snapshot = Snapshot.from_row(project_id, item)
    try:
        with registry.lock(project_id, reference, blocking=False):
            with (registry.root / "index-worker.lock").open("a") as worker_lock:
                holds_worker = _take_worker_lock(registry, project_id, reference, worker_lock)
                with _locks_guard:
                    rebuild_lock = _locks.setdefault(snapshot.collection, threading.Lock())
                if not rebuild_lock.acquire(blocking=False):
                    raise RevisionBusy("An embedding rebuild is running. Retry when it completes.")
                try:
                    current = registry.get_by_revision_id(project_id, revision_id)
                    if current is None:
                        return False
                    if registry.has_deployment(project_id, reference):
                        raise RevisionBusy("Stop the running deployment for this revision before removing it.")
                    with registry._connect() as db:
                        db.execute("BEGIN IMMEDIATE")
                        if not holds_worker and db.execute(
                                "SELECT 1 FROM index_jobs WHERE project_id=? AND commit_sha=? AND state='running' "
                                "UNION SELECT 1 FROM index_stages WHERE project_id=? AND commit_sha=? AND state='running'",
                                (project_id, reference, project_id, reference)).fetchone():
                            # The other job finished and the worker took this revision before it was marked.
                            raise RevisionBusy("The indexing job for this revision just started. Retry in a minute.")
                        db.execute("UPDATE snapshots SET state='deleting', updated_at=CURRENT_TIMESTAMP WHERE project_id=? AND revision_id=?", (project_id, revision_id))
                        db.execute("DELETE FROM index_jobs WHERE project_id=? AND commit_sha=?", (project_id, reference))
                        db.execute("DELETE FROM index_stages WHERE project_id=? AND commit_sha=?", (project_id, reference))

                    graph = CodePropertyGraph()
                    qdrant = graph._get_qdrant()
                    names = [entry.name for entry in qdrant.get_collections().collections]
                    vector_filter = models.Filter(must=[
                        models.FieldCondition(key="project_id", match=models.MatchValue(value=project_id)),
                        models.FieldCondition(key="revision_id", match=models.MatchValue(value=revision_id)),
                    ])
                    # The revision's own collections: vectors and saved-analysis knowledge
                    # (.archcore/knowledge-base/project-scoped-graph-identity.spec.md clause 12).
                    owned = (snapshot.collection, "knowledge_" + snapshot.collection)
                    for name in names:
                        if any(name == base or re.fullmatch(re.escape(base) + r"_cohere_[0-9a-f]{32}", name) for base in owned):
                            qdrant.delete_collection(name)
                        else:
                            qdrant.delete(collection_name=name, points_selector=models.FilterSelector(filter=vector_filter), wait=True)

                    store = graph._get_graph_store()
                    if store is None:
                        raise RuntimeError("Neo4j is unavailable")
                    _delete_graph_in_batches(store, [snapshot.collection, "sym_" + snapshot.collection,
                                                     "knowledge_" + snapshot.collection], project_id, revision_id)

                    try:
                        _remove_runtime(project_id, revision_id)
                    except HTTPError as exc:
                        raise RevisionStorageUnavailable(
                            f"ClickHouse rejected runtime cleanup (HTTP {exc.code}). Check its health, credentials and permissions, then retry removal."
                        ) from exc
                    except (URLError, TimeoutError, OSError) as exc:
                        raise RevisionStorageUnavailable(
                            "ClickHouse is unavailable. Start or reconnect the configured runtime storage, then retry removal."
                        ) from exc

                    client = storage._get_client()
                    for obj in client.list_objects(storage.tus_bucket, prefix=RAG_UPLOADS_PREFIX + "/", recursive=True):
                        tags = dict(client.get_object_tags(storage.tus_bucket, obj.object_name) or {})
                        same_source = tags.get("source-ref") == reference or tags.get("commit-sha") == reference
                        if (tags.get("project-id") == project_id
                                and (tags.get("revision-id") == revision_id
                                     or (not tags.get("revision-id") and same_source
                                         and tags.get("archive-sha256") == snapshot.source_archive_sha256))):
                            client.remove_object(storage.tus_bucket, obj.object_name)
                    archive_key = registry.archive_key(project_id, reference)
                    if archive_key:
                        storage.delete_snapshot_archive(archive_key)
                        if snapshot.commit_sha and not snapshot.dirty:
                            from infra.git_history import history_key
                            # Git-synchronized revisions keep their history next to the archive.
                            try:
                                history = history_key(archive_key, snapshot.commit_sha)
                            except ValueError:
                                history = None  # an archive key of another layout has no history beside it
                            if history:
                                storage.delete_snapshot_archive(history)
                    for remove in list(_removers.values()):
                        remove(project_id, revision_id)
                    saved = registry.get_runtime_setting("cohere_embedding_generations")
                    if saved and isinstance(saved.get("value"), dict):
                        state = saved["value"]
                        for key in ("active", "retained"):
                            if isinstance(state.get(key), dict):
                                state[key].pop(snapshot.collection, None)
                        registry.set_runtime_setting("cohere_embedding_generations", state)
                    with registry._connect() as db:
                        db.execute("UPDATE git_sources SET last_revision_id=NULL,last_commit_sha=NULL WHERE project_id=? AND last_revision_id=?", (project_id, revision_id))
                        db.execute("DELETE FROM deployments WHERE project_id=? AND commit_sha=? AND state!='running'", (project_id, reference))
                        db.execute("DELETE FROM snapshots WHERE project_id=? AND revision_id=? AND state='deleting'", (project_id, revision_id))
                        shared = db.execute("SELECT 1 FROM snapshots WHERE checksum=? LIMIT 1",
                                            (snapshot.source_archive_sha256,)).fetchone()
                    if not shared:
                        _remove_archive_caches(snapshot.source_archive_sha256)
                    return True
                finally:
                    rebuild_lock.release()
    except BlockingIOError as exc:
        raise RevisionBusy("This revision is being indexed or assessed. Retry when it completes.") from exc


_GRAPH_DELETE_BATCH = 2000


def _delete_graph_in_batches(store, collections: list[str], project_id: str, revision_id: str) -> None:
    """Delete the revision's graph nodes in small transactions: one transaction over a large
    revision exhausts the Neo4j heap. Each pass is idempotent, so a retry resumes where it stopped.

    UI map nodes carry only their collection, one per application folder of the revision. The core removes them, so
    they also go while the module that wrote them is switched off."""
    query = (
        "MATCH (n) WHERE n.collection IN $collections OR (n.project_id = $project AND n.revision_id = $revision) "
        "OR n.collection STARTS WITH $ui_folders "
        f"WITH n LIMIT {_GRAPH_DELETE_BATCH} DETACH DELETE n RETURN count(*) AS removed"
    )
    ui_map = ui_graph_collection(project_id, revision_id)
    params = {"collections": [*collections, ui_map], "ui_folders": ui_map + ":", "project": project_id,
              "revision": revision_id}
    while True:
        rows = store.structured_query(query, param_map=params)
        removed = rows[0]["removed"] if rows else 0
        if removed < _GRAPH_DELETE_BATCH:
            return


def _remove_archive_caches(archive_sha256: str) -> None:
    """The repo map, code-tools extraction and stored LSP export are keyed by archive checksum, so they go
    only when no revision (of any project) still has the same source bytes."""
    import logging

    from agent_tools.repo_map import remove_repo_map
    from agent_tools.source import drop_cached_revision
    from index.graph_gaps import remove as remove_gaps
    from lsp.export_store import remove_export

    for cleanup in (remove_repo_map, remove_gaps, drop_cached_revision, remove_export):
        try:
            cleanup(archive_sha256)
        except OSError as exc:  # derived data; a leftover costs disk, not correctness
            logging.getLogger(__name__).warning("Could not remove cached data for a removed revision: %s", exc)


def _remove_runtime(project_id: str, revision_id: str) -> None:
    from telemetry.clickhouse import ROLLUP_TABLE, ClickHouse

    runtime = ClickHouse()
    if not runtime.configured:
        return
    names = {runtime.table, runtime.trace_table, runtime.profile_table, "unresolved_symbols", ROLLUP_TABLE}
    parameters = {"mutations_sync": "1", "param_project_id": project_id, "param_revision_id": revision_id}
    for name in names:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", name):
            raise ValueError("Invalid runtime table configuration")
        columns = runtime.rows(
            "SELECT name FROM system.columns WHERE database={database:String} AND table={table_name:String}",
            project_id, revision_id, {"param_database": runtime.database, "param_table_name": name},
        )
        fields = {row["name"] for row in columns}
        if not fields:
            continue
        if {"project_id", "revision_id"}.issubset(fields):
            scope = "project_id={project_id:String} AND revision_id={revision_id:String}"
        elif "ResourceAttributes" in fields:
            scope = "ResourceAttributes['indexer.project_id']={project_id:String} AND ResourceAttributes['indexer.revision_id']={revision_id:String}"
        else:
            raise RuntimeError("A runtime table cannot be scoped to the selected revision")
        runtime.execute(f"ALTER TABLE `{runtime.database}`.`{name}` DELETE WHERE {scope}", extra_parameters=parameters, timeout=120)
