"""One startup warning when graph or vector data keyed by an archive file name exists.

Filename-keyed collections (``chunk_code_<stem>``, ``proj_knowledge_<stem>``,
``sym_<stem>``) were written before every collection belonged to one registered
revision. Nothing reads them for a revision any more, and nothing deletes them
automatically: they leave through data administration's dry-run, audited
deletion (.archcore/knowledge-base/project-scoped-graph-identity.spec.md
clause 15).
"""
from __future__ import annotations

import logging
import threading
from typing import Callable, Iterable

LEGACY_PREFIXES = ("chunk_code_", "proj_knowledge_", "sym_")
REVISION_SYM_PREFIX = "sym_snapshot_"
REMOVAL_PATH = ('Remove it under Data management (owner "legacy"), which plans the deletion '
                "as a dry run and audits it (POST /data-admin/deletions/plan).")

_LEGACY_GRAPH_CYPHER = """
MATCH (n)
WHERE (n:CodeSymbol OR n:Symbol) AND n.collection IS NOT NULL
  AND (n.collection STARTS WITH 'chunk_code_' OR n.collection STARTS WITH 'proj_knowledge_'
       OR (n.collection STARTS WITH 'sym_' AND NOT n.collection STARTS WITH 'sym_snapshot_'))
WITH n LIMIT 1
RETURN count(n) AS n
"""

logger = logging.getLogger(__name__)
_warned = False
_lock = threading.Lock()


def is_legacy_name(name: str) -> bool:
    return name.startswith(LEGACY_PREFIXES) and not name.startswith(REVISION_SYM_PREFIX)


def _qdrant_names() -> list[str]:
    from index.llamaindex_layer import list_qdrant_collections

    return list_qdrant_collections()


def _graph_has_legacy() -> bool:
    from index.llamaindex_layer import CodePropertyGraph

    store = CodePropertyGraph()._get_graph_store()
    if store is None:
        return False
    rows = store.structured_query(_LEGACY_GRAPH_CYPHER) or []
    return bool(rows and int(dict(rows[0]).get("n") or 0) > 0)


def warn_if_legacy_data(
    qdrant_names: Callable[[], Iterable[str]] = _qdrant_names,
    graph_has_legacy: Callable[[], bool] = _graph_has_legacy,
) -> bool:
    """Log the warning at most once per process; True when it was logged now.

    Each store is probed independently and an unreachable store counts as
    holding no legacy data, so the probe never fails startup.
    """
    global _warned
    with _lock:
        if _warned:
            return False
        found: list[str] = []
        try:
            names = sorted(n for n in qdrant_names() if is_legacy_name(str(n)))
            if names:
                shown = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
                found.append(f"Qdrant collections {shown}")
        except Exception:  # noqa: BLE001 — a probe failure must not block startup
            logger.debug("Legacy Qdrant probe failed", exc_info=True)
        try:
            if graph_has_legacy():
                found.append("Neo4j nodes")
        except Exception:  # noqa: BLE001 — a probe failure must not block startup
            logger.debug("Legacy Neo4j probe failed", exc_info=True)
        if not found:
            return False
        _warned = True
    logger.warning(
        "Graph or vector data keyed by an archive file name is still stored (%s). "
        "It is never read for a project revision. %s",
        "; ".join(found), REMOVAL_PATH,
    )
    return True


def start_legacy_data_check() -> threading.Thread:
    """Run the probe off the startup path so slow stores never delay the API."""
    thread = threading.Thread(target=warn_if_legacy_data, name="legacy-data-check", daemon=True)
    thread.start()
    return thread
