"""Inspection orchestration service.

Two ingestion surfaces, one read surface:

    * Tier-2/3 file reads (skeleton / attributes / method) go straight to the
      PHP exporter — exact source, no indexing cost.
    * Tier-4 queries (resolve / references / implementations / call hierarchy)
      run against a revision's ``sym_snapshot_<key>`` symbol graph that
      ``index()`` builds once per registered revision. Graph reads are pure and safe to call repeatedly.

Honesty contract: graph queries return only facts present in the indexed
project. A symbol that was never indexed resolves to an empty result — never a
guess. Failed Neo4j writes degrade to ``indexed: False`` with counts, never an
exception.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from inspection import cli as php_cli
from inspection.graph import (
    InspectionGraph,
    canonical_definition,
    default_origin,
    foreign_identity,
    language_for_path,
    node_key,
    node_properties,
)
from lsp.file_symbols import file_path, file_records, with_callers
from telemetry.snapshot import Snapshot, storage_id
from inspection.queries import SymbolGraphQuery

logger = logging.getLogger(__name__)

_TYPE_KINDS = ("class", "interface", "trait", "enum")



class InspectionService:
    """High-level Tier-2..4 inspection facade for one backend + graph."""

    def __init__(self, graph: InspectionGraph | None = None) -> None:
        self._graph = graph or InspectionGraph()
        self._query = SymbolGraphQuery(self._graph)

    # --- project file reads (exporter, no index) ----------------------------

    def skeleton(self, file_path: str) -> dict[str, Any]:
        return php_cli.inspect_skeleton(file_path)

    def attributes(
        self, file_path: str, class_name: str | None = None
    ) -> list[dict[str, Any]]:
        return php_cli.inspect_attributes(file_path, class_name)

    def method(self, file_path: str, method_name: str) -> dict[str, Any] | None:
        return php_cli.inspect_method(file_path, method_name)

    # --- graph indexing -----------------------------------------------------

    def index(
        self,
        project_dir: str,
        stem: str,
        exclude: list[str] | None = None,
        exported: dict[str, list[dict[str, Any]]] | None = None,
        snapshot: Snapshot | None = None,
        *,
        keep_known: bool = False,
    ) -> dict[str, Any]:
        """Export defs + refs and materialize the revision's ``sym_snapshot_<key>`` graph.

        ``exclude`` = extra relative dir segments skipped by the exporter
        (e.g. ``["tests", "coverage", "stubs"]``) — callers decide; the
        exporter always skips vendor/node_modules/.git noise.

        ``keep_known``: definitions that are in the graph keep their properties.

        Returns counts; ``indexed`` False when Neo4j is unreachable (export
        already happened — re-callable once the store is back).
        """
        if snapshot is None:
            # Symbol graphs belong to one registered revision; filename-keyed
            # sym_<stem> graphs are retired
            # (.archcore/knowledge-base/project-scoped-graph-identity.spec.md clause 8).
            raise ValueError("Symbol graphs are built only for a registered project revision")
        collection = "sym_" + snapshot.collection
        if exported is not None:
            payload = exported
        else:
            try:
                payload = php_cli.inspect_index(project_dir, exclude)
            except Exception:
                # Keep the older two-command boundary as a compatibility
                # fallback for older PHP images and hermetic callers that
                # provide the legacy exporters directly.
                payload = {
                    "definitions": php_cli.inspect_symbols(project_dir, exclude),
                    "references": php_cli.inspect_references(project_dir, exclude),
                }
        defs = payload.get("definitions", [])
        refs = with_callers(defs, payload.get("references", []))
        # A file is a symbol only where it calls something that the project defines.
        by_fqn = _def_index(defs)
        targets = {_node_key_for_record(d) for d in defs}
        defs = [*defs, *file_records([r for r in refs if file_path(r.get("scope")) and self._target_key(r, by_fqn) in targets])]

        nodes = [self._def_node(d, collection) for d in defs]
        node_rows = [n for n in nodes if n is not None]
        # Edges join only definitions that got a node; anonymous classes and their members get none.
        noded = {n["id"] for n in node_rows}
        scoped_ids = {}
        if snapshot is not None:
            for record, node in zip(defs, nodes):
                if node is None:
                    continue
                try:
                    symbol = canonical_definition(record)
                except ValueError:
                    symbol = None  # another language's name (_def_node only lets those through)
                identity = symbol or f"declaration:{record.get('kind')}:{record.get('fqn')}"
                scoped = storage_id(snapshot.project_id, snapshot.reference, identity)
                if scoped in scoped_ids.values() or node["id"] in scoped_ids:
                    raise ValueError("Ambiguous duplicate inspection definition")
                scoped_ids[node["id"]] = scoped
                node["id"] = scoped
                node["properties"].update(snapshot.metadata())
        written = self._graph.upsert_nodes(node_rows, **({"keep_known": True} if keep_known else {})) if node_rows else 0
        if snapshot is not None and written != len(node_rows):
            raise RuntimeError("Snapshot inspection nodes incomplete")

        if not written:
            return {
                "collection": collection,
                "indexed": False,
                "definitions": len(defs),
                "references": len(refs),
                "nodes": 0,
                "relations": 0,
                "links": 0,
            }

        # Which precise producers covered this collection, for change impact coverage (F8).
        producers = payload.get("producers")
        if isinstance(producers, dict) and producers:
            self._graph.upsert_coverage(collection, producers)

        # Declared relationships (extends/implements/uses_trait) — link only
        # when both endpoints were defined in this project.
        decl_rows = []
        for d in defs:
            src = _node_key_for_record(d)
            if src not in noded:
                continue
            for rel in d.get("relations") or []:
                target = by_fqn.get(rel.get("target", ""))
                if not target or _node_key_for_record(target) not in noded:
                    continue
                decl_rows.append(
                    {
                        "source_id": src,
                        "target_id": _node_key_for_record(target),
                        "kind": rel.get("kind", ""),
                    }
                )
        if snapshot is not None:
            _scope_edges(decl_rows, scoped_ids)
        relations = self._graph.upsert_declaration_relations(decl_rows)
        if snapshot is not None and relations != len(decl_rows):
            raise RuntimeError("Snapshot inspection declarations incomplete")

        # Use-sites → REFERENCES edges (only when both ends are known).
        def_keys = {_node_key_for_record(d) for d in defs} & noded
        ref_rows = []
        linked = 0
        via_counts: dict[str, int] = {}
        for r in refs:
            src = self._source_key(r)
            if src is None or src not in def_keys:
                continue
            dst = self._target_key(r, by_fqn)
            if dst is None or dst not in def_keys:
                continue
            via = r.get("via")
            if r.get("kind") == "method_call" and via:
                via_counts[str(via)] = via_counts.get(str(via), 0) + 1
            ref_rows.append(
                {
                    "source_id": src,
                    "target_id": dst,
                    "kind": r.get("kind", "method_call"),
                    "file": r.get("file", ""),
                    "line": r.get("line", 0),
                    "to_member": r.get("to_member"),
                    "origin": r.get("origin") or default_origin(language_for_path(r.get("file"))),
                }
            )
            linked += 1
        if snapshot is not None:
            _scope_edges(ref_rows, scoped_ids)
        links = self._graph.upsert_references(ref_rows)
        if snapshot is not None and links != len(ref_rows):
            raise RuntimeError("Snapshot inspection references incomplete")

        return {
            "collection": collection,
            "indexed": True,
            "definitions": len(defs),
            "references": len(refs),
            "nodes": len(node_rows),
            "relations": relations,
            "links": links,
            "unlinked": len(refs) - linked,
            "via": via_counts,
        }

    def add_references(self, snapshot: Snapshot, export: dict[str, Any], producers: dict[str, Any], *,
                       replaces_parser: bool = False) -> None:
        """Add a precise producer's references to the revision's existing graph, and the definitions the parser missed.

        A definition the parser knows keeps the parser's kind, lines and other properties: SCIP may give the line of
        the name alone, and calls an interface a class. An edge the parser also found takes the precise origin.
        ``replaces_parser``: the PHP language server answered for every definition, so the parser's remaining edges
        are wrong and go. ``producers`` is ``{name: {status, languages}}`` of every precise producer so far, with
        ``replaced_parser`` for the languages whose parser edges went.
        """
        collection = "sym_" + snapshot.collection
        if export.get("definitions"):
            self.index("", snapshot.key, exported={"definitions": self._with_known_kinds(snapshot, export["definitions"]),
                                                   "references": export.get("references") or []},
                       snapshot=snapshot, keep_known=True)
            if replaces_parser:
                self._graph.delete_parser_references(collection)
        self._graph.upsert_coverage(collection, producers)

    def _with_known_kinds(self, snapshot: Snapshot, definitions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """``definitions`` with the kind under which the graph holds each type. The kind is part of a type's node
        identity, so another one would add the type a second time."""
        def node(kind: str, record: dict[str, Any]) -> str:
            return storage_id(snapshot.project_id, snapshot.reference, f"declaration:{kind}:{record.get('fqn')}")

        given = {(record.get("kind"), record.get("fqn")) for record in definitions}
        types = [record for record in definitions if record.get("kind") in _TYPE_KINDS and record.get("fqn")]
        known = self._graph.existing_ids([node(kind, record) for record in types for kind in _TYPE_KINDS])
        renamed = {}
        for record in types:
            if node(record["kind"], record) in known:
                continue
            kind = next((kind for kind in _TYPE_KINDS if node(kind, record) in known), None)
            if kind and (kind, record["fqn"]) not in given:
                renamed[id(record)] = {**record, "kind": kind}
        return [renamed.get(id(record), record) for record in definitions]

    # --- graph queries ------------------------------------------------------

    @property
    def query(self) -> SymbolGraphQuery:
        return self._query

    def resolve_symbol(self, collection: str, symbol: str) -> list[dict[str, Any]]:
        """Tier-4 lsp_resolve_symbol stand-in (fqn-first, then by name)."""
        fqn = symbol.strip().removeprefix("\\")
        rows = self._query.resolve_by_fqn(collection, fqn)
        if rows:
            return rows
        rows = self._query.resolve_by_name(collection, symbol.strip())
        if rows:
            return rows
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", fqn) and hasattr(self._query, "resolve_function_by_suffix"):
            rows = self._query.resolve_function_by_suffix(collection, fqn)
            if rows:
                return rows
        return self._resolve_partial(collection, fqn)

    def _resolve_partial(self, collection: str, symbol: str) -> list[dict[str, Any]]:
        """Partly qualified names: `User::isAdmin`, `Models\\User`, `User.isAdmin`, `User->isAdmin`.

        Looks up the last segment by name and keeps definitions whose full name ends with
        the given qualifier, so `User::isAdmin` matches `App\\Models\\User::isAdmin` only.
        """
        partial = re.sub(r"->|\.(?=[A-Za-z_][A-Za-z0-9_]*$)", "::", symbol.strip())
        last = re.split(r"::|\\", partial)[-1]
        if not last or last == partial:
            return []
        candidates = list(self._query.resolve_by_name(collection, last))
        if hasattr(self._query, "resolve_function_by_suffix") and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", last):
            candidates += self._query.resolve_function_by_suffix(collection, last)
        seen: set[str] = set()
        matches = []
        for row in candidates:
            fqn = str(row.get("fqn") or "")
            if (fqn == partial or fqn.endswith("\\" + partial)) and fqn not in seen:
                seen.add(fqn)
                matches.append(row)
        return matches

    def list_projects(self) -> list[dict[str, Any]]:
        return self._query.list_projects()

    def list_definitions(self, collection: str, **filters: Any) -> dict[str, Any]:
        return self._query.list_definitions(collection, **filters)

    def find_implementations(self, collection: str, fqn: str) -> list[dict[str, Any]]:
        return self._query.find_implementations(collection, fqn)

    def find_references(
        self, collection: str, fqn: str, name: str | None = None
    ) -> list[dict[str, Any]]:
        return self._query.find_references(collection, fqn, name=name)

    def call_hierarchy(
        self, collection: str, fqn: str, name: str | None = None
    ) -> dict[str, Any]:
        return self._query.call_hierarchy(collection, fqn, name=name)

    def runtime_coverage(self, collection: str) -> dict[str, Any]:
        return self._query.runtime_coverage(collection)

    # --- record mapping helpers --------------------------------------------

    def _def_node(self, record: dict[str, Any], collection: str) -> dict | None:
        kind = record.get("kind")
        if kind not in (
            "class", "interface", "trait", "enum", "method", "property",
            "class_const", "function", "const", "file",
        ):
            return None
        if kind in ("class", "interface", "trait", "enum") and not str(record.get("fqn") or "").strip():
            # Anonymous migration classes have no stable symbol identity and
            # commonly appear once per migration file.
            return None
        if kind == "method":
            try:
                if canonical_definition(record) is None:
                    return None
            except ValueError:
                # A TypeScript or Vue method such as `visitorSchoolName$` is not a PHP identifier. Keep its node
                # without a symbol ID; failing here aborted the whole index after the embedding work was done.
                if not foreign_identity(record):
                    raise
        if kind in ("property", "class_const") and str(record.get("fqn") or "").startswith("::"):
            # Members of an anonymous class (test doubles, migrations) share the class's lack of identity.
            return None
        fqn = record.get("fqn", "")
        name = record.get("name", "")
        return {
            "id": node_key(kind, fqn, name),
            "properties": node_properties(record, collection),
        }

    def _source_key(self, ref: dict[str, Any]) -> str | None:
        """Scope string → owning def key (method/function/file)."""
        scope = ref.get("scope")
        if not scope:
            return None
        path = file_path(scope)
        if path is not None:
            return node_key("file", scope, path)
        if "::" in scope:
            _owner, _, member = scope.rpartition("::")
            return node_key("method", scope, member)
        return node_key("function", scope, scope)

    def _target_key(
        self, ref: dict[str, Any], by_fqn: dict[str, dict[str, Any]]
    ) -> str | None:
        kind = ref.get("kind")
        to_fqn = ref.get("to_fqn")
        member = ref.get("to_member")
        if not to_fqn:
            return None
        to_fqn = str(to_fqn).lstrip("\\")
        if kind in ("static_call", "method_call") and member:
            # Target is a method on a known class.
            return node_key("method", f"{to_fqn}::{member}", member)
        if kind == "property_fetch" and member:
            # Target is a property node (`Owner::$name`); LSP indexing emits these.
            return node_key("property", f"{to_fqn}::{member}", member)
        # new / instanceof / catch / class_const / function_call → def record.
        target = by_fqn.get(to_fqn)
        if target is None:
            return None
        return _node_key_for_record(target)


def _scope_edges(rows: list[dict], ids: dict[str, str]) -> None:
    for row in rows:
        row["source_id"] = ids[row["source_id"]]
        row["target_id"] = ids[row["target_id"]]


def _def_index(defs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """First record per fqn (classes first where kinds collide)."""
    order = {"class": 0, "interface": 0, "trait": 0, "enum": 0,
             "function": 1, "const": 1}
    index: dict[str, dict[str, Any]] = {}
    for d in defs:
        fqn = d.get("fqn", "")
        if not fqn:
            continue
        existing = index.get(fqn)
        if existing and order.get(existing.get("kind"), 9) <= order.get(d.get("kind"), 9):
            continue
        index[fqn] = d
    return index


def _node_key_for_record(record: dict[str, Any]) -> str:
    return node_key(
        record.get("kind", ""),
        record.get("fqn", ""),
        record.get("name"),
    )


_inspection_service: InspectionService | None = None


def inspection_service() -> InspectionService:
    """Module-level lazy singleton (safe to import without Neo4j up)."""
    global _inspection_service
    if _inspection_service is None:
        _inspection_service = InspectionService()
    return _inspection_service
