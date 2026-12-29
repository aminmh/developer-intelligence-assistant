"""Stored Sentry issue summaries, the sync cursor, exception vectors and symbol properties
(.archcore/runtime-telemetry/sentry-runtime-evidence.spec.md clauses 15–17, 19)."""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from uuid import NAMESPACE_URL, uuid5

from telemetry.sentry.connection import store_path

logger = logging.getLogger(__name__)

# Consumers count an issue as recent when Sentry last saw it within this many days.
RECENT_DAYS = 14

_SYMBOLS_CYPHER = """
UNWIND $data AS row
MATCH (s:Symbol {collection: $collection, symbol_id: row.symbol_id})
SET s.sentry_error_count = row.count, s.sentry_last_seen = row.last_seen, s.sentry_issue_ids = row.issue_ids
RETURN count(*) AS count
"""
# Symbols that no longer throw in this revision lose their Sentry properties.
_CLEAR_CYPHER = """
MATCH (s:Symbol {collection: $collection})
WHERE s.sentry_error_count IS NOT NULL AND NOT s.symbol_id IN $symbol_ids
REMOVE s.sentry_error_count, s.sentry_last_seen, s.sentry_issue_ids
RETURN count(*) AS count
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def thrown_at(frames: list[dict[str, Any]]) -> str | None:
    """The symbol an issue is attributed to: its innermost resolved in-app frame."""
    return next((f["symbol_id"] for f in frames if f.get("symbol_id")), None)


class SentryIssueStore:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else store_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS sentry_issues (
                project_id TEXT NOT NULL, issue_id TEXT NOT NULL, revision_id TEXT, release_unmatched INTEGER NOT NULL,
                exception_type TEXT NOT NULL, normalized_message TEXT NOT NULL, frames_json TEXT NOT NULL,
                symbol_id TEXT, count INTEGER NOT NULL, first_seen TEXT, last_seen TEXT, permalink TEXT,
                release TEXT, environment TEXT, updated_at TEXT NOT NULL, PRIMARY KEY (project_id, issue_id))""")
            db.execute("CREATE INDEX IF NOT EXISTS sentry_issues_revision ON sentry_issues(project_id, revision_id)")
            if "substatus" not in {row[1] for row in db.execute("PRAGMA table_info(sentry_issues)")}:
                db.execute("ALTER TABLE sentry_issues ADD COLUMN substatus TEXT")
            for column, kind in (("issue_type", "TEXT"), ("duration_ms", "INTEGER"), ("request_name", "TEXT"),
                                 ("handler_symbol_id", "TEXT")):
                if column not in {row[1] for row in db.execute("PRAGMA table_info(sentry_issues)")}:
                    db.execute(f"ALTER TABLE sentry_issues ADD COLUMN {column} {kind}")
            db.execute("""CREATE TABLE IF NOT EXISTS sentry_cursors (
                project_id TEXT PRIMARY KEY, last_seen TEXT NOT NULL, updated_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS sentry_trace_cursors (
                project_id TEXT PRIMARY KEY, last_seen TEXT NOT NULL, updated_at TEXT NOT NULL)""")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        issue = dict(row)
        issue["frames"] = json.loads(issue.pop("frames_json"))
        issue["release_unmatched"] = bool(issue["release_unmatched"])
        return issue

    def upsert(self, project_id: str, summary: dict[str, Any], revision_id: str | None,
               release_unmatched: bool) -> None:
        """One row per Sentry issue and project; a later sync updates it."""
        frames = summary["frames"]
        with self._connect() as db:
            db.execute("""INSERT INTO sentry_issues (project_id, issue_id, revision_id, release_unmatched,
                exception_type, normalized_message, frames_json, symbol_id, count, first_seen, last_seen, permalink,
                release, environment, updated_at, substatus, issue_type, duration_ms, request_name, handler_symbol_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, issue_id) DO UPDATE SET revision_id=excluded.revision_id,
                release_unmatched=excluded.release_unmatched, exception_type=excluded.exception_type,
                normalized_message=excluded.normalized_message, frames_json=excluded.frames_json,
                symbol_id=excluded.symbol_id, count=excluded.count, first_seen=excluded.first_seen,
                last_seen=excluded.last_seen, permalink=excluded.permalink, release=excluded.release,
                environment=excluded.environment, updated_at=excluded.updated_at, substatus=excluded.substatus,
                issue_type=excluded.issue_type, duration_ms=excluded.duration_ms, request_name=excluded.request_name,
                handler_symbol_id=excluded.handler_symbol_id""",
                       (project_id, summary["issue_id"], revision_id, int(release_unmatched),
                        summary["exception_type"], summary["normalized_message"], json.dumps(frames),
                        thrown_at(frames), summary["count"], summary["first_seen"], summary["last_seen"],
                        summary["permalink"], summary["release"], summary["environment"], _now(),
                        summary.get("substatus"), summary.get("issue_type"), summary.get("duration_ms"),
                        summary.get("transaction"), summary.get("handler_symbol_id")))

    def issues(self, project_id: str, *, revision_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        sql, params = "SELECT * FROM sentry_issues WHERE project_id=?", [project_id]
        if revision_id:
            sql += " AND revision_id=?"
            params.append(revision_id)
        sql += " ORDER BY last_seen DESC LIMIT ?"
        with self._connect() as db:
            return [self._row(row) for row in db.execute(sql, (*params, max(1, min(limit, 1000)))).fetchall()]

    def symbol_errors(self, project_id: str, revision_id: str) -> list[dict[str, Any]]:
        """Per symbol of a revision: issue count total, newest last seen, issue ids (clause 16)."""
        with self._connect() as db:
            rows = db.execute("""SELECT symbol_id, SUM(count) AS count, MAX(last_seen) AS last_seen,
                GROUP_CONCAT(issue_id) AS issue_ids FROM sentry_issues
                WHERE project_id=? AND revision_id=? AND symbol_id IS NOT NULL GROUP BY symbol_id""",
                              (project_id, revision_id)).fetchall()
        return [{"symbol_id": r["symbol_id"], "count": int(r["count"] or 0), "last_seen": r["last_seen"],
                 "issue_ids": sorted((r["issue_ids"] or "").split(","))[:50]} for r in rows]

    def errors_by_symbol(self, project_id: str, symbol_ids: list[str] | None = None, *,
                         days: int = RECENT_DAYS) -> dict[str, dict[str, Any]]:
        """Clauses 30–31: issues seen in the last ``days`` per thrown-at symbol, across the project's revisions.

        Symbol ids are canonical (stable across revisions), and each issue is one row per project, so an
        issue counts once whichever revision its release resolved to.
        """
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        sql = ("SELECT symbol_id, issue_id, count, last_seen FROM sentry_issues "
               "WHERE project_id=? AND symbol_id IS NOT NULL AND last_seen >= ?")
        params: list[Any] = [project_id, since]
        if symbol_ids is not None:
            wanted = sorted({s for s in symbol_ids if s})
            if not wanted:
                return {}
            sql += f" AND symbol_id IN ({','.join('?' * len(wanted))})"
            params += wanted
        out: dict[str, dict[str, Any]] = {}
        with self._connect() as db:
            for row in db.execute(sql, params).fetchall():
                entry = out.setdefault(row["symbol_id"], {"issues": 0, "events": 0, "last_seen": None, "issue_ids": []})
                entry["issues"] += 1
                entry["events"] += int(row["count"] or 0)
                if row["last_seen"] and (entry["last_seen"] is None or row["last_seen"] > entry["last_seen"]):
                    entry["last_seen"] = row["last_seen"]
                entry["issue_ids"].append(row["issue_id"])
        for entry in out.values():
            entry["issue_ids"] = sorted(entry["issue_ids"])[:20]
        return out

    def cursor(self, project_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT last_seen FROM sentry_cursors WHERE project_id=?", (project_id,)).fetchone()
        return row["last_seen"] if row else None

    def set_cursor(self, project_id: str, last_seen: str) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO sentry_cursors (project_id, last_seen, updated_at) VALUES (?, ?, ?) "
                       "ON CONFLICT(project_id) DO UPDATE SET last_seen=excluded.last_seen, updated_at=excluded.updated_at",
                       (project_id, last_seen, _now()))

    def trace_cursor(self, project_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT last_seen FROM sentry_trace_cursors WHERE project_id=?", (project_id,)).fetchone()
        return row["last_seen"] if row else None

    def set_trace_cursor(self, project_id: str, last_seen: str) -> None:
        """Clause 28: the newest transaction time up to which every trace was stored."""
        with self._connect() as db:
            db.execute("INSERT INTO sentry_trace_cursors (project_id, last_seen, updated_at) VALUES (?, ?, ?) "
                       "ON CONFLICT(project_id) DO UPDATE SET last_seen=excluded.last_seen, updated_at=excluded.updated_at",
                       (project_id, last_seen, _now()))


# --- exception vectors (clause 15) --------------------------------------------------------------------

def point_id(project_id: str, issue_id: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"indexr-sentry-issue:{project_id}:{issue_id}"))


def write_exception_vectors(project_id: str, issues: list[dict[str, Any]], revisions: dict[str, dict[str, Any]], *,
                            qdrant: Any = None, embed: Callable[[list[str]], list[list[float]]] | None = None) -> int:
    """Upsert one ``runtime_exceptions`` point per issue with ``source: sentry``."""
    from index.embeddings import embeddings_off

    if not issues or (embed is None and embeddings_off()):
        return 0
    from qdrant_client import models

    from infra.settings import settings

    if qdrant is None:
        from qdrant_client import QdrantClient

        qdrant = QdrantClient(url=settings.qdrant_url)
    if embed is None:
        from index.embeddings import embed_texts as embed
    collection = "runtime_exceptions_cohere_v5" if settings.embedding_provider == "cohere" else "runtime_exceptions"
    frames_text = [[f.get("symbol_id") or f"{f.get('path')}:{f.get('line')}" for f in issue["frames"]] for issue in issues]
    vectors = embed([f"{i['exception_type']} {i['normalized_message']} {' '.join(t)}"
                     for i, t in zip(issues, frames_text)])
    if not qdrant.collection_exists(collection):
        qdrant.create_collection(collection_name=collection, vectors_config=models.VectorParams(
            size=len(vectors[0]), distance=models.Distance.COSINE))
    points = []
    for issue, vector, frames in zip(issues, vectors, frames_text):
        revision = revisions.get(issue["revision_id"] or "", {})
        points.append(models.PointStruct(id=point_id(project_id, issue["issue_id"]), vector=vector, payload={
            "source": "sentry", "project_id": project_id, "revision_id": issue["revision_id"],
            "commit_sha": revision.get("commit_sha"), "symbol_id": issue["symbol_id"] or "",
            "exception_type": issue["exception_type"], "normalized_message": issue["normalized_message"],
            "top_frames": frames, "observations": issue["count"], "last_seen": issue["last_seen"],
            "sentry_issue_id": issue["issue_id"], "permalink": issue["permalink"],
            "release_unmatched": issue["release_unmatched"], "trace_ids": [],
        }))
    qdrant.upsert(collection_name=collection, points=points, wait=False)
    return len(points)


# --- symbol properties (clauses 16–17) ----------------------------------------------------------------

def write_symbol_errors(collection: str, rows: list[dict[str, Any]], *, graph_store: Any = None) -> int:
    """Set ``sentry_*`` on thrown-at symbols and clear them elsewhere; ``runtime_*`` is never touched."""
    if graph_store is None:
        from inspection.graph import InspectionGraph

        graph_store = InspectionGraph()._get_store()
    if graph_store is None:
        raise RuntimeError("The symbol graph is unavailable")
    graph_store.structured_query(_CLEAR_CYPHER, param_map={"collection": collection,
                                                           "symbol_ids": [r["symbol_id"] for r in rows]})
    if not rows:
        return 0
    result = graph_store.structured_query(_SYMBOLS_CYPHER, param_map={"collection": collection, "data": rows})
    first = (result or [{}])[0]
    return int(dict(first).get("count") or 0)


def recent_symbol_errors(project_id: str, symbol_ids: list[str]) -> dict[str, Any]:
    """Recent issues of these symbols, for the change impact report (registered in main.py, clause 31)."""
    return {"window_days": RECENT_DAYS, "symbols": SentryIssueStore().errors_by_symbol(project_id, symbol_ids)}
