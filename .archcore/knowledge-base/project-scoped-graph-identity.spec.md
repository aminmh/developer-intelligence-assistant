---
title: "Project-Scoped Graph and Vector Identity"
status: draft
tags:
  - "api"
---

## Purpose & Scope

Normative for how indexed data of one project is kept apart from every other project's in Neo4j and Qdrant. Every graph node, graph edge and vector collection written from now on belongs to exactly one registered revision and is named from it, never from an uploaded file's name.

Covered: upload identity, orchestration and parse on uploads, saved analyses (knowledge, structure and code-index saves), inspection indexing, graph reads used by retrieval and navigation, and data written before this contract.

Not covered: how a revision is registered (@api/Python-Service/app/telemetry/registry.py), cross-repository identity (@.archcore/platform/organization-platform-later.plan.md).

Background: before this contract, an older flow named collections after the archive's file stem (`chunk_code_<stem>`, `proj_knowledge_<stem>`, `sym_<stem>`). Node ids were bare hashes (`node_key`, `node_id_for`), and `MERGE … SET +=` moved a node into whichever project wrote it last. Two projects uploading `Archive.zip` shared one collection (README "Known limitations").

## Surface

- Revision identity: `Snapshot`, `storage_id` (@api/Python-Service/app/telemetry/snapshot.py). Collections: `snapshot_<key>` (vectors, `CodeSymbol`), `sym_snapshot_<key>` (`Symbol`), `knowledge_snapshot_<key>` (saved-analysis knowledge, new).
- Upload: @api/Python-Service/app/index/upload_service.py, @api/Python-Service/app/index/storage.py `put_rag_file`.
- Orchestration and parse: `POST /orchestrate`, `POST /api/rag/parse-code` (@api/Python-Service/app/main.py), @api/Python-Service/app/pipelines/orchestrator.py.
- Saved analyses: `POST /analysis` → @api/Python-Service/app/analysis/analysis_service.py `persist_for_bundle`.
- Inspection indexing: `POST /inspect/index` (@api/Python-Service/app/inspection/http.py), auto-grounding (@api/Python-Service/app/inspection/auto.py).
- Graph reads: @api/Python-Service/app/index/llamaindex_layer.py `_NEIGHBOURS_CYPHER`, `_HAS_KNOWLEDGE_CYPHER`, `_collection_stem`; @api/Python-Service/app/inspection/queries.py.
- Ownership and removal: @api/Python-Service/app/data_admin/ownership.py, @api/Python-Service/app/code_quality/revision_deletion.py.
- Profile cache and domain concepts: @api/Python-Service/app/projects/knowledge_cache.py; `index_domain_for_workspace` (@api/Python-Service/app/analysis/analysis_service.py); `_domain_project_id`, `_resolve_project_profile`, `get_domain_behavior_usages` (@api/Python-Service/app/main.py).

## Normative Behavior

1. WHEN an archive upload names no project id, the upload service MUST reject it with HTTP 400.
2. WHEN orchestration or parsing targets an upload without a project id, the API MUST reject it with HTTP 409.
3. WHEN an orchestration job finishes, the orchestrator MUST store the job's snapshot identity in its result bundle.
4. WHEN a saved analysis writes knowledge, the analysis service MUST use collection `knowledge_snapshot_<key>` of the job's revision.
5. WHEN a saved analysis writes knowledge nodes, the analysis service MUST give each node a `storage_id` id and the revision's `project_id` and `revision_id`.
6. WHEN a code-index save targets a revision, the analysis service MUST reference the revision's existing collections and MUST NOT re-ingest them.
7. IF a result bundle has no snapshot identity, THEN the analysis service MUST refuse the save with a legacy-upload error.
8. WHEN the inspection service builds a symbol graph, the inspection service MUST write only to a `sym_snapshot_<key>` collection.
9. WHEN knowledge links to code, the analysis service MUST set `collection` on each `HAS_KNOWLEDGE` edge.
10. WHEN retrieval expands graph neighbours, the retriever MUST keep only neighbours whose node `collection` equals the searched collection.
11. WHEN retrieval reads knowledge links, the retriever MUST filter `HAS_KNOWLEDGE` edges by the searched collection.
12. WHEN a revision is removed, the revision service MUST also remove its `knowledge_snapshot_<key>` vectors and graph nodes.
13. WHEN data administration classifies `knowledge_snapshot_<key>`, the ownership classifier MUST assign it to that key's revision.
14. WHEN a navigation tool or grounding planner needs a symbol graph, the caller MUST resolve it from the project and revision, never a file stem.
15. WHEN the service starts and filename-keyed graph data exists, the service MUST log one warning naming the data-admin removal path.
16. WHEN the orchestrator caches a framework or structure profile, the orchestrator MUST key it by the job's revision collection.
17. WHEN an answer reads a cached profile, the answer path MUST look it up by the pinned revision collection.
18. WHEN domain concepts are indexed for a saved analysis, the analysis service MUST read the bundle revision's source under that revision's project id.
19. WHEN an answer or behaviour lookup reads domain concepts, the caller MUST take the project id from the pinned or saved revision.

## Constraints & Invariants

- No new graph node id is computed without a project id and a source reference.
- Filename-keyed data is never deleted automatically; removal goes through data administration's dry-run, audited deletion (@.archcore/data-management/deletes-are-dry-run-planned-and-audited.adr.md).
- Snapshot indexing paths, which already scope ids (`inspection/service.py` `index` with a snapshot, `telemetry/snapshot.py` `prepare_chunks`), keep their id scheme unchanged.
- The web app already requires a project id for uploads (@web/src/services/uploadIdentity.ts); clause 1 closes the direct-API path.

## Failure Behavior

- F1. IF a legacy upload is used for orchestration, THEN the API MUST answer 409 with a message asking to upload again with a project id.
- F2. IF the graph store is unreachable during a knowledge save, THEN the analysis service MUST save the analysis row and report the skipped link.
- F3. IF filename-keyed collections exist, THEN retrieval for a revision MUST NOT read them.

## Conformance

- Two projects that upload the same `Archive.zip` with the same class get disjoint graph nodes, vectors and neighbour retrieval.
- Removing one revision removes its knowledge collection and nodes and leaves the other project's intact.
- A direct API upload without a project id gets 400; orchestrating a legacy upload gets 409.

## Clarifications

- 2026-11-27: the user chose to retire the filename-keyed paths rather than add an owner key to their ids.
- 2026-11-28: clauses 16–19 added while starting Phase 3. The framework-profile cache and the domain-concept index were still keyed by the archive file stem, so two `Archive.zip` uploads shared a profile and a concept set, and the concept index read its source from a workspace found by file name. Concepts already stored under a file stem stay until removed through data administration.