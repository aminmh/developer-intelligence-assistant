"""Bounded call-reachability traces for revision-scoped assessment evidence.

This adapter follows indexed symbol calls from request-input methods to
sensitive-operation methods. It does not claim variable-level taint/data-flow.

Call edges come from the revision's symbol graph when it has them (origins scip,
lsp, semantic producers, syntax producers, and runtime for calls only observed
running; the most precise wins per call), else from the chunks' own
``called_symbols`` with coverage marked partial (lsp-first-symbol-navigation plan,
Phase 3a).

Sources and sinks come only from ``reachability_model`` records of the language plugins
and the detected framework plugins, matched against producer facts (``sites``: calls
and request inputs with their enclosing symbol), never from regular expressions over
source text (@.archcore/code-quality/language-fact-producers.spec.md, rules 32-34). A
language with call edges but no model for a flow type is reported unavailable for it.
"""
from __future__ import annotations

from collections import deque
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Any

from telemetry.snapshot import Snapshot, source_filter, validate_project_id, validate_revision_id

TRACER_VERSION = "call-reachability-4"
MAX_GRAPH_NODES = 20_000
MAX_GRAPH_EDGES = 60_000
MAX_TRACES = 3
MAX_PATH_NODES = 8
MAX_TRAVERSAL_STEPS = 50_000
MAX_EXCERPT_CHARS = 900
MAX_UNRESOLVED_DETAILS = 100

FLOW_LABELS = {"request_input_to_sensitive_sink": "request-input to sensitive-operation"}
_CALLABLE_TYPES = {"method", "function", "class_method", "classmethod"}
def _origin_rank(origin: Any) -> int:
    """Most precise producer first: scip, lsp, semantic, syntax, then runtime
    (@.archcore/code-quality/language-fact-producers.spec.md, rule 21). Runtime edges (indexr-otel)
    rank last: they fill in calls no static producer resolved (facades, magic methods, container
    resolution) and never replace a static edge."""
    from producers.ranking import origin_rank

    return origin_rank(origin)


def _unavailable(revision_id: str, reason: str) -> dict[str, Any]:
    return {
        "status": "unavailable",
        "revision_id": revision_id,
        "tracer_version": TRACER_VERSION,
        "languages": [],
        "flow_types": [],
        "edge_types": ["resolved_static_call"],
        "node_count": 0,
        "edge_count": 0,
        "trace_count": 0,
        "unresolved_edge_count": 0,
        "limits": _limits(),
        "reason": reason,
    }


def _norm(value: Any) -> str:
    return str(value or "").strip().lstrip("\\").casefold()


def _matches(match: dict[str, Any], site: dict[str, Any]) -> bool:
    """Whether one producer fact (a call or an input) is what a reachability model describes."""
    if "language_input" in match:
        wanted, found = match["language_input"], site.get("input")
        return isinstance(found, dict) and all(_norm(found.get(key)) == _norm(value) for key, value in wanted.items())
    call = site.get("call")
    if not isinstance(call, dict):
        return False
    if "callee_symbol" in match:
        symbol = f"{call.get('class')}::{call.get('name')}" if call.get("class") else call.get("name")
        return _norm(symbol) == _norm(match["callee_symbol"])
    return all(_norm(call.get(key)) == _norm(value) for key, value in match["call"].items())


def _model_roles(models: list[Any], sites: list[dict[str, Any]], symbol_to_id: dict[str, str],
                 nodes: dict[str, dict[str, Any]]) -> dict[tuple[str, str], set[str]]:
    """``{(flow type, role): node ids}``: nodes holding a site that a model of their language matches."""
    by_language: dict[str, list[tuple[Any, dict[str, Any]]]] = {}
    for model in models:
        by_language.setdefault(str(model.language), []).append((model, model.match_dict()))
    roles: dict[tuple[str, str], set[str]] = {}
    for site in sites:
        node_id = symbol_to_id.get(_norm(site.get("scope")))
        if node_id is None or nodes[node_id]["language"] != site.get("language"):
            continue
        for model, match in by_language.get(str(site.get("language")), ()):
            if _matches(match, site):
                roles.setdefault((str(model.flow_type), str(model.role)), set()).add(node_id)
    return roles


def _model_gaps(models: list[Any], languages: list[str], flow_types: list[str]) -> list[dict[str, str]]:
    """Languages with call-graph nodes that lack a source or sink model for a flow type (rule 34)."""
    have = {(str(m.language), str(m.flow_type), str(m.role)) for m in models}
    return [{"language": language, "flow_type": flow_type, "missing": role}
            for language in languages for flow_type in flow_types for role in ("source", "sink")
            if (language, flow_type, role) not in have]


def _limits() -> dict[str, int]:
    return {
        "nodes": MAX_GRAPH_NODES,
        "edges": MAX_GRAPH_EDGES,
        "traces": MAX_TRACES,
        "path_nodes": MAX_PATH_NODES,
        "traversal_steps": MAX_TRAVERSAL_STEPS,
        "excerpt_chars_per_node": MAX_EXCERPT_CHARS,
    }


def _location(payload: dict[str, Any], business_files: set[str]) -> tuple[str, int, int] | None:
    file = payload.get("file_path") or payload.get("file")
    if not isinstance(file, str) or not file or len(file) > 300:
        return None
    path = PurePosixPath(file)
    if path.is_absolute() or ".." in path.parts or "\\" in file or path.as_posix() not in business_files:
        return None
    start = payload.get("start_line")
    end = payload.get("end_line")
    if type(start) is not int or start < 1 or type(end) is not int or end < start:
        return None
    return path.as_posix(), start, end


def _symbol(payload: dict[str, Any]) -> str | None:
    value = payload.get("fq_symbol_name") or payload.get("symbol_identity") or payload.get("symbol_name")
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip().lstrip("\\")[:300]


def _call_target(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lstrip("\\")[:300]
    return normalized or None


def build_call_traces(
    project_id: str,
    revision_id: str,
    snapshot: dict[str, Any],
    chunks: list[dict[str, Any]],
    business_files: list[str],
    *,
    truncated: bool = False,
    graph_edges: list[dict[str, Any]] | None = None,
    sites: list[dict[str, Any]] | None = None,
    models: list[Any] | None = None,
    resolved_languages: frozenset[str] = frozenset(),
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Build deterministic source-to-sink call paths.

    Nodes come from AST chunks. Edges come from ``graph_edges`` (the symbol graph's
    caller → callee calls) when given and non-empty, else from the chunks' own calls.
    A node is a source or sink when one of its ``sites`` (producer facts with the
    enclosing ``scope`` symbol) matches a ``reachability_model`` record in ``models``.
    ``resolved_languages`` are those whose parser references in the symbol graph were replaced by a complete
    language-server run: what the parser could not resolve is then no gap in ``graph_edges``.
    """
    validate_project_id(project_id)
    validate_revision_id(revision_id)
    commit_sha = snapshot.get("commit_sha")
    archive_hash = snapshot.get("source_archive_sha256")
    try:
        expected_collection = Snapshot(project_id, commit_sha, archive_hash).collection
    except (TypeError, ValueError):
        return _unavailable(revision_id, "The selected revision has invalid source identity metadata."), []
    if (snapshot.get("state") != "ready" or snapshot.get("project_id") != project_id
            or snapshot.get("revision_id") != revision_id
            or snapshot.get("collection_name") != expected_collection):
        return _unavailable(revision_id, "The selected revision does not have a ready matching index."), []
    if not isinstance(business_files, list) or not business_files:
        return _unavailable(revision_id, "No inventoried business source files were available to trace."), []
    if not models:
        return _unavailable(
            revision_id,
            "No language or framework plugin provides a reachability model for this revision's languages.",
        ), []
    if sites is None:
        return _unavailable(revision_id, "Language facts for this revision were unavailable, so no source or sink "
                                         "could be located."), []

    allowed_files = {item for item in business_files if isinstance(item, str)}
    nodes: dict[str, dict[str, Any]] = {}
    symbol_to_id: dict[str, str] = {}
    ambiguous_symbols: set[str] = set()
    unresolved_count = 0
    unresolved_details: list[dict[str, Any]] = []
    edge_count = 0
    limit_reasons: list[str] = ["node_limit"] if truncated else []

    for payload in chunks:
        if len(nodes) >= MAX_GRAPH_NODES:
            limit_reasons.append("node_limit")
            break
        if not isinstance(payload, dict):
            continue
        if (payload.get("project_id") != project_id
                or payload.get("revision_id") != revision_id
                or any(payload.get(key) != value for key, value in source_filter(snapshot).items())
                or payload.get("source_archive_sha256") != archive_hash
                or payload.get("dirty") is not False
                or payload.get("collection") != expected_collection):
            continue
        if str(payload.get("node_type") or payload.get("type") or "").lower() not in _CALLABLE_TYPES:
            continue
        location = _location(payload, allowed_files)
        symbol = _symbol(payload)
        code = payload.get("code")
        if location is None or symbol is None or not isinstance(code, str) or not code:
            continue
        key = symbol.casefold()
        # Ambiguous names cannot safely become call targets.
        if key in ambiguous_symbols:
            continue
        node_id = sha256(f"{project_id}:{revision_id}:{location[0]}:{location[1]}:{key}".encode()).hexdigest()
        if key in symbol_to_id and symbol_to_id[key] != node_id:
            symbol_to_id.pop(key, None)
            ambiguous_symbols.add(key)
            continue
        symbol_to_id[key] = node_id
        nodes[node_id] = {
            "node_id": node_id,
            "symbol": symbol,
            "language": str(payload.get("language") or "php"),
            "file": location[0],
            "start_line": location[1],
            "end_line": location[2],
            "code": code[:MAX_EXCERPT_CHARS],
            "calls": sorted({target.casefold() for item in (payload.get("called_symbols") or [])
                              if (target := _call_target(item))}),
        }
        if graph_edges and nodes[node_id]["language"] in resolved_languages:
            continue
        try:
            unresolved_references = max(0, int(payload.get("unresolved_reference_count") or 0))
            unresolved_count += unresolved_references
            if unresolved_references and len(unresolved_details) < MAX_UNRESOLVED_DETAILS:
                unresolved_details.append({
                    "source_symbol": symbol, "file": location[0], "line": location[1],
                    "target_symbol": None, "reason": "exporter_unresolved_references",
                    "count": unresolved_references,
                })
        except (TypeError, ValueError):
            unresolved_count += 1

    # Remove ambiguous symbols that were seen more than once.
    present_ids = set(nodes)
    symbol_to_id = {key: node_id for key, node_id in symbol_to_id.items() if node_id in present_ids}
    adjacency: dict[str, list[str]] = {node_id: [] for node_id in nodes}
    edge_origin: dict[tuple[str, str], str] = {}
    use_graph = bool(graph_edges)
    if not use_graph:
        limit_reasons.append("graph_edges_unavailable")
    else:
        best: dict[tuple[str, str], str] = {}
        for edge in graph_edges or []:
            if not isinstance(edge, dict):
                continue
            caller = _call_target(edge.get("caller"))
            callee = _call_target(edge.get("callee"))
            source_id = symbol_to_id.get(caller.casefold()) if caller else None
            if source_id is None:
                continue  # the caller is outside the inventoried business source
            target_id = symbol_to_id.get(callee.casefold()) if callee else None
            if target_id is None:
                unresolved_count += 1
                if len(unresolved_details) < MAX_UNRESOLVED_DETAILS:
                    unresolved_details.append({
                        "source_symbol": nodes[source_id]["symbol"], "file": nodes[source_id]["file"],
                        "line": nodes[source_id]["start_line"], "target_symbol": callee,
                        "reason": "ambiguous_target" if callee and callee.casefold() in ambiguous_symbols
                        else "target_not_indexed", "count": 1,
                    })
                continue
            pair = (source_id, target_id)
            origin = str(edge.get("origin") or "php-parser")
            if pair not in best or _origin_rank(origin) < _origin_rank(best[pair]):
                best[pair] = origin
        for (source_id, target_id), origin in sorted(best.items()):
            if edge_count >= MAX_GRAPH_EDGES:
                limit_reasons.append("edge_limit")
                break
            adjacency[source_id].append(target_id)
            edge_origin[(source_id, target_id)] = origin
            edge_count += 1
        for node_id, node in nodes.items():
            adjacency[node_id].sort(key=lambda value: (nodes[value]["file"], nodes[value]["start_line"],
                                                       nodes[value]["symbol"].casefold()))
            # Calls neither the parser nor the graph resolved stay explicit unknowns.
            dynamic = sum(1 for target in node["calls"] if target.startswith("__unknown::"))
            unresolved_count += dynamic
            if dynamic and len(unresolved_details) < MAX_UNRESOLVED_DETAILS:
                unresolved_details.append({
                    "source_symbol": node["symbol"], "file": node["file"], "line": node["start_line"],
                    "target_symbol": None, "reason": "dynamic_call_unresolved", "count": dynamic,
                })
    for node_id, node in ([] if use_graph else nodes.items()):
        for target_name in node["calls"]:
            target_id = symbol_to_id.get(target_name)
            if target_id is None:
                # Calls outside this PHP/business-source graph are explicit unknowns.
                unresolved_count += 1
                if len(unresolved_details) < MAX_UNRESOLVED_DETAILS:
                    unresolved_details.append({
                        "source_symbol": node["symbol"], "file": node["file"],
                        "line": node["start_line"], "target_symbol": target_name,
                        "reason": "ambiguous_target" if target_name in ambiguous_symbols else "target_not_indexed",
                        "count": 1,
                    })
                continue
            adjacency[node_id].append(target_id)
            edge_count += 1
            if edge_count >= MAX_GRAPH_EDGES:
                limit_reasons.append("edge_limit")
                break
        adjacency[node_id].sort(key=lambda value: (nodes[value]["file"], nodes[value]["start_line"], nodes[value]["symbol"].casefold()))
        if edge_count >= MAX_GRAPH_EDGES:
            break

    roles = _model_roles(models, sites, symbol_to_id, nodes)
    flow_types = sorted({str(model.flow_type) for model in models})
    node_languages = sorted({node["language"] for node in nodes.values()})
    model_gaps = _model_gaps(models, node_languages, flow_types)
    traces: list[dict[str, Any]] = []
    traversal_steps = 0
    pairs = [(flow_type, source_id) for flow_type in flow_types for source_id in sorted(
        roles.get((flow_type, "source"), set()),
        key=lambda value: (nodes[value]["file"], nodes[value]["start_line"], nodes[value]["symbol"].casefold()))]
    for flow_type, source_id in pairs:
        sink_ids = roles.get((flow_type, "sink"), set())
        if len(traces) >= MAX_TRACES or traversal_steps >= MAX_TRAVERSAL_STEPS:
            break
        queue = deque([(source_id, [source_id])])
        seen = {source_id}
        found_sink = False
        while queue:
            current, path = queue.popleft()
            traversal_steps += 1
            if current in sink_ids:
                found_sink = True
                traces.append(_trace(project_id, revision_id, nodes, path, edge_origin) | {"flow_type": flow_type})
                if len(traces) >= MAX_TRACES:
                    break
            if len(path) >= MAX_PATH_NODES:
                continue
            for neighbor in adjacency.get(current, []):
                if neighbor in seen:
                    continue
                seen.add(neighbor)
                queue.append((neighbor, [*path, neighbor]))
                if traversal_steps >= MAX_TRAVERSAL_STEPS:
                    break
            if traversal_steps >= MAX_TRAVERSAL_STEPS:
                break
        if found_sink and len(traces) >= MAX_TRACES:
            break
    if traversal_steps >= MAX_TRAVERSAL_STEPS:
        limit_reasons.append("traversal_step_limit")
    if len(traces) >= MAX_TRACES and pairs:
        limit_reasons.append("trace_limit")

    status = "partial" if truncated or unresolved_count or limit_reasons or model_gaps else "complete"
    reason = (
        ("Call reachability is shown; variable-level data flow is not proven. "
        + ("The symbol graph had no call edges for this revision, so the chunks' own calls were used. "
           if not use_graph else "")
        + ("Some graph edges are unresolved or outside the indexed business-source scope. "
           if truncated or unresolved_count or limit_reasons else "")
        + "".join(f"No {gap['missing']} model for {gap['flow_type']} in {gap['language']}; that flow is unavailable "
                  f"for {gap['language']}. " for gap in model_gaps)).rstrip()
        if status == "partial" else
        "Call reachability is complete only for the sources and sinks the language and framework plugins model, in "
        "the indexed business-source scope; variable-level data flow is not proven."
    )
    summary = {
        "status": status,
        "revision_id": revision_id,
        "tracer_version": TRACER_VERSION,
        "languages": sorted({str(model.language) for model in models} & set(node_languages)),
        "flow_types": flow_types,
        "model_gaps": model_gaps,
        "edge_types": ["resolved_static_call"],
        "edge_source": "symbol_graph" if use_graph else "chunk_calls",
        "edge_origins": sorted(set(edge_origin.values())) if use_graph else ["php-parser"],
        "node_count": len(nodes),
        "edge_count": edge_count,
        "trace_count": len(traces),
        "unresolved_edge_count": unresolved_count,
        "unresolved_edges": sorted(
            unresolved_details,
            key=lambda item: (item["file"], item["line"], item["source_symbol"].casefold(),
                              item["target_symbol"] or "", item["reason"]),
        )[:MAX_UNRESOLVED_DETAILS],
        "limits": _limits(),
        "limits_reached": sorted(set(limit_reasons)),
        "reason": reason,
    }
    evidence = [{
        "evidence_id": item["evidence_id"],
        "kind": "semantic_trace",
        "category": "security",
        "rule": TRACER_VERSION,
        "file": item["nodes"][0]["file"],
        "line": item["nodes"][0]["start_line"],
        "message": (
            f"{FLOW_LABELS.get(item['flow_type'], item['flow_type'])} call path ({len(item['nodes'])} symbols); "
            "call reachability only, variable-level data flow unproven."
        ),
        "context_snippet": "\n".join(
            f"{node['symbol']} at {node['file']}:{node['start_line']}-{node['end_line']}\n{node['code']}"
            for node in item["source_code"]
        )[:MAX_EXCERPT_CHARS * MAX_PATH_NODES],
        "trace": {"nodes": item["nodes"], "edges": item["edges"]},
    } for item in traces]
    return summary, evidence


def _trace(project_id: str, revision_id: str, nodes: dict[str, dict[str, Any]], path: list[str],
           edge_origin: dict[tuple[str, str], str] | None = None) -> dict[str, Any]:
    evidence_id = "ev_" + sha256(
        f"{project_id}:{revision_id}:{TRACER_VERSION}:{'|'.join(path)}".encode()
    ).hexdigest()[:16]
    return {
        "evidence_id": evidence_id,
        "nodes": [{key: nodes[node_id][key] for key in ("symbol", "file", "start_line", "end_line")}
                  for node_id in path],
        "source_code": [{key: nodes[node_id][key] for key in ("symbol", "file", "start_line", "end_line", "code")}
                        for node_id in path],
        "edges": [{"type": "resolved_static_call", "from": nodes[left]["symbol"],
                   "to": nodes[right]["symbol"], "file": nodes[left]["file"],
                   "line": nodes[left]["start_line"],
                   "origin": (edge_origin or {}).get((left, right), "php-parser")}
                  for left, right in zip(path, path[1:])],
    }


def retrieve_revision_call_traces(
    project_id: str,
    revision_id: str,
    snapshot: dict[str, Any],
    business_files: list[str],
    *, include_design_signals: bool = True,
    sites: list[dict[str, Any]] | None = None,
    models: list[Any] | None = None,
    vocabulary: dict | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Read only the selected ready snapshot's Qdrant payloads and trace calls.

    ``sites`` and ``models`` come from the revision's language facts and the plugins'
    ``reachability_model`` records (see ``framework_evidence.language_records``).
    """
    validate_project_id(project_id)
    validate_revision_id(revision_id)
    if snapshot.get("state") != "ready" or snapshot.get("project_id") != project_id or snapshot.get("revision_id") != revision_id:
        return _unavailable(revision_id, "The selected revision does not have a ready matching index."), []
    try:
        from qdrant_client.models import FieldCondition, Filter, MatchValue
        from index.llamaindex_layer import CodePropertyGraph

        commit_sha = snapshot.get("commit_sha")
        archive_hash = snapshot.get("source_archive_sha256")
        expected_collection = Snapshot(project_id, commit_sha, archive_hash).collection
        if snapshot.get("collection_name") != expected_collection:
            return _unavailable(revision_id, "The selected revision index identity does not match its source snapshot."), []
        from index.embedding_rebuild import active_vector_collection
        vector_collection = active_vector_collection(expected_collection)
        if vector_collection is None:
            return _unavailable(revision_id, "Rebuild Cohere embeddings for this revision in Knowledge Base before assessment."), []
        qdrant = CodePropertyGraph()._get_qdrant()
        scroll_filter = Filter(must=[
            FieldCondition(key="project_id", match=MatchValue(value=project_id)),
            FieldCondition(key="revision_id", match=MatchValue(value=revision_id)),
            *[FieldCondition(key=key, match=MatchValue(value=value))
              for key, value in source_filter(snapshot).items()],
            FieldCondition(key="source_archive_sha256", match=MatchValue(value=archive_hash)),
            FieldCondition(key="dirty", match=MatchValue(value=False)),
            FieldCondition(key="collection", match=MatchValue(value=vector_collection)),
        ])
        rows: list[dict[str, Any]] = []
        offset = None
        truncated = False
        while True:
            records, next_offset = qdrant.scroll(
                collection_name=vector_collection,
                scroll_filter=scroll_filter,
                limit=min(256, MAX_GRAPH_NODES + 1 - len(rows)),
                offset=offset,
                with_payload=True,
                with_vectors=False,
            )
            for record in records:
                payload = dict(record.payload or {})
                if payload.get("collection") == vector_collection:
                    # Pure trace builders consume the logical snapshot identity.
                    rows.append({**payload, "collection": expected_collection})
            if len(rows) > MAX_GRAPH_NODES:
                rows = rows[:MAX_GRAPH_NODES]
                truncated = True
                break
            if next_offset is None:
                break
            offset = next_offset
        flow_summary, flow_evidence = build_call_traces(
            project_id, revision_id, snapshot, rows, business_files, truncated=truncated,
            graph_edges=_graph_call_edges(expected_collection), sites=sites, models=models,
            resolved_languages=_resolved_languages(expected_collection),
        )
        if not include_design_signals:
            return flow_summary, flow_evidence
        try:
            from code_quality.php_design import build_php_design_signals

            design_summary, design_evidence = build_php_design_signals(
                project_id, revision_id, snapshot, rows, business_files, truncated=truncated,
                vocabulary=vocabulary,
            )
        except Exception:
            design_summary, design_evidence = ({
                "status": "unavailable", "revision_id": revision_id,
                "analyzer_version": "php-solid-design-signals-1", "languages": ["php"],
                "principles_with_static_signals": [],
                "principles_requiring_semantic_evidence": [],
                "chunk_count": 0, "class_count": 0, "method_count": 0,
                "signal_count": 0, "signals_truncated": False,
                "reason": "The selected revision's PHP design index could not be analyzed.",
            }, [])
        flow_summary["php_design_signals"] = design_summary
        return flow_summary, [*flow_evidence, *design_evidence]
    except Exception:
        return _unavailable(revision_id, "The selected revision's PHP call graph could not be read."), []


def _resolved_languages(collection: str) -> frozenset[str]:
    """Languages whose parser references a complete language-server run replaced in the revision's symbol graph."""
    try:
        from inspection.service import InspectionService

        coverage = InspectionService().query.producer_coverage("sym_" + collection) or {}
        return frozenset((coverage.get("lsp") or {}).get("replaced_parser") or ())
    except Exception:  # noqa: BLE001 — the parser's gaps then count, as without a language server
        return frozenset()


def _graph_call_edges(collection: str) -> list[dict[str, Any]] | None:
    """The revision's symbol-graph call edges (``sym_<snapshot collection>``); None when unreadable."""
    try:
        from inspection.graph import InspectionGraph

        return InspectionGraph().call_edges("sym_" + collection, limit=MAX_GRAPH_EDGES)
    except Exception:  # noqa: BLE001 — the tracer falls back to chunk calls
        return None
