"""Find the saved Runtime schema baseline that describes the database behind a sampled request.

Draw.io schema loading stores an immutable baseline per extraction, with the container, database and engine it
came from. Index analysis reads that baseline (never the edited draft) so its evidence is what was extracted.
"""
from __future__ import annotations

from typing import Any

from analysis.schema_drafts import DraftNotFound, SchemaDraftStore

MAX_TABLES = 20
MAX_INDEXES_PER_TABLE = 30
MAX_COLUMNS_PER_TABLE = 80
_MYSQL_FAMILY = {"mysql", "mariadb"}


def _same_engine(span_system: str | None, engine: str) -> bool:
    system = (span_system or "").lower()
    if not system:
        return True
    if system in _MYSQL_FAMILY and engine in _MYSQL_FAMILY:
        return True
    return system in {"postgresql", "postgres"} and engine == "postgresql"


def _table_key(table_id: str) -> str:
    return str(table_id).rsplit(".", 1)[-1].rsplit(":", 1)[-1].lower()


def _matches(source: dict, db_system: str | None, db_namespace: str | None) -> bool:
    provenance = source.get("provenance") or {}
    if not _same_engine(db_system, str(provenance.get("engine", ""))):
        return False
    return not db_namespace or str(provenance.get("database", "")).lower() == db_namespace.lower()


def _describe(table: dict) -> dict:
    names = {column["id"]: column["name"] for column in table["columns"]}
    keys = [{"kind": key["kind"], "columns": [names[c] for c in key["column_ids"] if c in names]}
            for key in table.get("keys", [])]
    indexes = [{"name": index["name"], "columns": [names[c] for c in index["column_ids"] if c in names],
                "unique": bool(index.get("unique"))}
               for index in table.get("indexes", [])[:MAX_INDEXES_PER_TABLE]]
    return {
        "name": table["name"],
        "columns": [{"name": column["name"], "type": column["type"]} for column in table["columns"][:MAX_COLUMNS_PER_TABLE]],
        "keys": keys,
        "indexes": indexes,
        # Expression, partial, prefix and non-BTREE indexes are kept only as raw text by the extractor.
        "unsupported_indexes": [str(text)[:300] for text in table.get("inspection_metadata", [])[:10]],
    }


def resolve_baseline(store: SchemaDraftStore, project_id: str, db_system: str | None, db_namespace: str | None,
                     table_ids: list[str]) -> dict[str, Any]:
    """Tables, columns, keys and indexes for ``table_ids`` from the newest matching saved Runtime baseline.

    Returns ``{"status": "no_baseline"}`` when none matches. Tables absent from the baseline are listed in
    ``missing_tables`` rather than guessed.
    """
    wanted = {_table_key(table_id) for table_id in table_ids if isinstance(table_id, str)}
    for source in store.list():  # newest first
        provenance = source.get("provenance")
        if not provenance or provenance.get("project_id") != project_id or not _matches(source, db_system, db_namespace):
            continue
        try:
            draft = store.get(source["id"])
        except DraftNotFound:
            continue
        by_name = {table["name"].lower(): table for table in draft["baseline"]["tables"]}
        found = [by_name[name] for name in sorted(wanted) if name in by_name][:MAX_TABLES]
        return {
            "status": "ok",
            "draft_id": source["id"],
            "extracted_at": provenance.get("extracted_at"),
            "engine": provenance.get("engine"),
            "engine_version": provenance.get("engine_version"),
            "database": provenance.get("database"),
            "complete": bool((provenance.get("coverage") or {}).get("complete")),
            "tables": [_describe(table) for table in found],
            "missing_tables": sorted(wanted - {table["name"].lower() for table in found}),
        }
    return {"status": "no_baseline"}
