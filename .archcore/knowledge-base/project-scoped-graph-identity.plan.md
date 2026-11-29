---
title: "Implement Project-Scoped Graph and Vector Identity"
status: draft
tags:
  - "api"
---

## Goal

Implement @.archcore/knowledge-base/project-scoped-graph-identity.spec.md: retire the filename-keyed write paths so every new node, edge and collection belongs to one registered revision, then scope the reads and handle the data that is already stored.

Baseline (2026-11-28):
- Snapshot paths already scope ids by `storage_id` (@api/Python-Service/app/inspection/service.py lines 105–117, @api/Python-Service/app/telemetry/snapshot.py `prepare_chunks`).
- Older writers still use bare ids:
  - saved analyses (`persist_analysis`, `persist_structure`, `persist_code_index` in @api/Python-Service/app/analysis/analysis_service.py);
  - `POST /inspect/index` (@api/Python-Service/app/inspection/http.py);
  - auto-grounding (@api/Python-Service/app/inspection/auto.py).
- Uploads without a project id are still accepted by @api/Python-Service/app/index/upload_service.py `store_direct`.

## Tasks

### Phase 1: Stop filename-keyed writes

1. [x] T1 Reject archive uploads without a project id in the upload service
   - files: @api/Python-Service/app/index/upload_service.py @api/Python-Service/app/tests/test_upload_revision_identity.py
   - covers: project-scoped-graph-identity#1
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_upload_revision_identity.py -k requires_project` passes
   - proof: `pytest tests/test_upload_revision_identity.py -k requires_project` @ f05dedf

2. [ ] T2 Reject orchestration and parsing of legacy uploads with 409
   - files: @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_graph_identity.py
   - covers: project-scoped-graph-identity#2, project-scoped-graph-identity#F1
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_graph_identity.py -k legacy_upload` passes

3. [x] T3 Store the job's snapshot identity in the durable result bundle
   - files: @api/Python-Service/app/pipelines/orchestrator.py @api/Python-Service/app/tests/test_graph_identity.py
   - covers: project-scoped-graph-identity#3
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_graph_identity.py -k bundle_identity` passes
   - proof: `pytest tests/test_graph_identity.py -k bundle_identity` @ f05dedf

4. [ ] T4 Write saved-analysis knowledge to the revision's knowledge collection with scoped ids
   - files: @api/Python-Service/app/analysis/analysis_service.py @api/Python-Service/app/projects/project_context.py @api/Python-Service/app/tests/test_graph_identity.py
   - covers: project-scoped-graph-identity#4-5, project-scoped-graph-identity#7, project-scoped-graph-identity#9, project-scoped-graph-identity#F2
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_graph_identity.py -k "knowledge_scoped or legacy_bundle"` passes

5. [x] T5 Make code-index saves reference the revision's collections without re-ingesting
   - files: @api/Python-Service/app/analysis/analysis_service.py @api/Python-Service/app/tests/test_graph_identity.py
   - covers: project-scoped-graph-identity#6
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_graph_identity.py -k code_index_save` passes
   - proof: `pytest tests/test_graph_identity.py -k code_index_save` @ f05dedf

6. [x] T6 Restrict inspection indexing and auto-grounding to revision symbol graphs
   - files: @api/Python-Service/app/inspection/http.py @api/Python-Service/app/inspection/auto.py @api/Python-Service/app/tests/test_inspection_http.py
   - covers: project-scoped-graph-identity#8
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_inspection_http.py -k "registered_revision or filename_keyed"` passes
   - proof: `pytest tests/test_inspection_http.py -k "registered_revision or filename_keyed"` @ f05dedf

7. [ ] T7 Remove and classify `knowledge_snapshot_` data with its revision
   - files: @api/Python-Service/app/code_quality/revision_deletion.py @api/Python-Service/app/data_admin/ownership.py @api/Python-Service/app/tests/test_graph_identity.py
   - covers: project-scoped-graph-identity#12-13
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_graph_identity.py tests/test_data_admin.py -k knowledge_ownership` passes

### Phase 2: Collection-scoped reads

8. [x] T8 Keep CALLS neighbours inside the searched collection
   - files: @api/Python-Service/app/index/llamaindex_layer.py @api/Python-Service/app/tests/test_graph_identity.py
   - covers: project-scoped-graph-identity#10, project-scoped-graph-identity#F3
   - detail: `_NEIGHBOURS_CYPHER` requires `m.collection = $collection` and drops the `''` match-all; each searched collection expands within its own graph collection (a Cohere generation maps back to its revision collection); broad search skips `knowledge_snapshot_*` as it already skips `snapshot_*`, and a pinned `knowledge_snapshot_*` needs its revision ready.
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_graph_identity.py -k neighbours` passes
   - proof: `pytest tests/test_graph_identity.py -k neighbours` @ 202d356

9. [x] T9 Pair revision vectors with their knowledge collection and filter `HAS_KNOWLEDGE` by it
   - files: @api/Python-Service/app/index/llamaindex_layer.py @api/Python-Service/app/tests/test_graph_identity.py
   - covers: project-scoped-graph-identity#11
   - detail: `snapshot_<key>` ↔ `knowledge_snapshot_<key>` become sibling and counterpart; `_HAS_KNOWLEDGE_CYPHER` matches only edges whose `collection` is the pair's knowledge collection, and the far node must be in the pair. Legacy `proj_knowledge_*` edges carry no collection, so their leg returns nothing.
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_graph_identity.py -k knowledge_link` passes
   - proof: `pytest tests/test_graph_identity.py -k knowledge_link` @ 202d356

10. [x] T10 Read the symbol-graph leg only from the revision's `sym_snapshot_<key>` graph
    - files: @api/Python-Service/app/index/llamaindex_layer.py @api/Python-Service/app/rag/context_plan.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_graph_identity.py
    - covers: project-scoped-graph-identity#14, project-scoped-graph-identity#F3
    - detail: `_collection_stem` is replaced by a resolver mapping `snapshot_<key>` and `knowledge_snapshot_<key>` to `sym_snapshot_<key>` and every filename-keyed name to none; `sym_collection_exists` takes a collection name.
    - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_graph_identity.py -k sym_leg` passes
    - proof: `pytest tests/test_graph_identity.py -k sym_leg` @ 202d356

11. [x] T11 Plan revision collections in the grounding planner
    - files: @api/Python-Service/app/rag/context_plan.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_graph_identity.py
    - covers: project-scoped-graph-identity#14
    - detail: a pinned `snapshot_<key>` plans itself plus `knowledge_snapshot_<key>` when it exists, with `has_sym` probed on `sym_snapshot_<key>`; filename-only and filename-keyed plans never probe or use a `sym_<stem>` graph.
    - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_graph_identity.py -k planner` passes
    - proof: `pytest tests/test_graph_identity.py -k planner` @ 202d356

12. [ ] T12 Resolve navigation, behaviour-usage and inspection-HTTP graphs from the revision
    - files: @api/Python-Service/app/agent_tools/navigation.py @api/Python-Service/app/main.py @api/Python-Service/app/inspection/http.py @api/Python-Service/app/tests/test_graph_identity.py
    - covers: project-scoped-graph-identity#14
    - detail: navigation drops the `sym_<Path(filename).stem>` fallback; domain-behaviour usages read `sym_` + the saved row's revision collection (`knowledge_snapshot_<key>` → `sym_snapshot_<key>`) and report `unavailable-index` for filename-keyed rows; inspection HTTP no longer turns a `stem` into a collection.
    - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_graph_identity.py -k "navigation or usages or stem"` passes

### Phase 3: Remaining file-name keys and data written before this contract

13. [x] T13 Warn once at startup when filename-keyed graph or vector data exists
    - files: @api/Python-Service/app/index/legacy_data.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_graph_identity.py
    - covers: project-scoped-graph-identity#15
    - detail: checks Qdrant collection names and one bounded Neo4j count in a background thread; the warning names Data management (owner "legacy") and `POST /data-admin/deletions/plan`; no deletion.
    - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_graph_identity.py -k legacy_warning` passes
    - proof: `pytest tests/test_graph_identity.py -k legacy_warning` @ 667b015

14. [x] T14 Key the framework-profile cache by revision
    - files: @api/Python-Service/app/projects/knowledge_cache.py @api/Python-Service/app/pipelines/orchestrator.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_graph_identity.py
    - covers: project-scoped-graph-identity#16-17
    - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_graph_identity.py -k profile_cache` passes
    - proof: `pytest tests/test_graph_identity.py -k profile_cache` @ 667b015

15. [ ] T15 Index and read domain concepts by revision and project id
    - files: @api/Python-Service/app/analysis/analysis_service.py @api/Python-Service/app/main.py @api/Python-Service/app/telemetry/registry.py @api/Python-Service/app/tests/test_graph_identity.py @api/Python-Service/app/tests/test_domain_rag_integration.py
    - covers: project-scoped-graph-identity#18-19
    - detail: the source comes from the revision's archive (the agent's read-only `_revision_root`); answers map a pinned `snapshot_*`/`knowledge_snapshot_*` collection to its project through the registry; filename-only requests get no domain context.
    - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_graph_identity.py -k domain_concepts` passes

16. [ ] T16 Remove the README limitation and document the removal path
    - files: @README.md
    - covers: project-scoped-graph-identity#15
    - done when: `grep -c "not project-scoped" README.md` prints 0 and README names the Data management removal of legacy data

## Acceptance Criteria

- Two projects uploading the same `Archive.zip` with the same class keep disjoint graphs, vectors and neighbour retrieval.
- Removing one revision removes its knowledge collection and nodes only.
- The full suite shows no new failures against the baseline in @.archcore/agent-tools/implement-change-impact-analysis.plan.md.

## Dependencies

- @.archcore/knowledge-base/project-scoped-graph-identity.spec.md — the contract.
- @.archcore/data-management/deletes-are-dry-run-planned-and-audited.adr.md — old data leaves only through audited deletion.
- Hazard: the API working tree on `feature/agent-code-tools` holds uncommitted work in `main.py` and `index/indexing_service.py` → keep this plan's edits to the named lines and commit only this plan's hunks.

## Clarifications

- 2026-11-28: Phase 1 committed as `f05dedf` (only this plan's hunks; other uncommitted work in `main.py` stays out). T1, T3, T5 and T6 pass at that commit. Three tasks stay open although their code is in the commit:
  - T2 and T4: their tests `import main`, and at `f05dedf` (as at its parent `fcdc363`) `analysis/schema_drafts.py` imports the untracked `analysis/schema_runtime.py`, so `import main` fails on a clean checkout. They pass in the working tree. Record the proof at the first commit that adds `schema_runtime.py`.
  - T7: removal is committed and its test passes. The ownership classification lives in the untracked `data_admin/` package, so its change and test (`test_knowledge_ownership_follows_its_revision`, moved to `tests/test_data_admin.py`) wait for that package's commit.
  - T6's original check named no existing test; it now names the inspection HTTP tests that cover the clause.
  - Checks mount the source (`-v $PWD/Python-Service/app:/app`) because the `python-api` image copies an old tree.
- 2026-11-28: Phase 3 committed as `667b015` (only this plan's hunks of `main.py`; the bug-reporting start in the same `lifespan` hunk stayed out). T13 and T14 pass at that commit. T15 stays open: its revision-source test passes, but its answer-side test imports `main`, which fails on a clean checkout for the reason given for T2 and T4, as do `test_domain_rag_integration.py` and `test_domain_browsing.py`; record its proof with theirs. T16 cannot cite a commit (see below).
- 2026-11-28 (before commit): Phase 3 T13–T16 implemented in the working tree. `tests/test_graph_identity.py` has 29 tests, all passing; `test_domain_rag_integration.py` and `test_domain_browsing.py` were moved to revision anchors. Full suite: 20 failed + 1 collection error, no failure that the Phase 2 run did not have.
- 2026-11-28: behaviour changes in Phase 3:
  - The API logs one startup warning when filename-keyed collections or nodes exist; the probe runs in a background thread and never deletes.
  - The framework-profile cache keys by revision collection; a job without a snapshot identity is not cached.
  - Domain concepts are indexed from the revision's own archive (the agent's read-only revision extract) under the revision's project id. The file-name workspace helpers `_retained_workspace`, `_prepare_workspace_http` and `_recover_workspace` were removed.
  - `index_domain_for_workspace(filename)` became `index_domain_for_revision(snapshot)`; `reconcile_domain_index` takes a snapshot; `POST /domain/reconcile` takes `project_id` + `revision_id` (no web caller existed).
  - Answers get domain context only when pinned to a ready revision collection. Web chat on a project job pins `snapshot_<key>`; a route that indexes nothing leaves the job without a collection, so its answer now has no domain context where the archive name used to supply one.
  - Saved-analysis domain endpoints (`domain-concepts`, `domain-context`, domain model, usages, enrich) take the project from the saved row's revision collection; an older filename-keyed row answers 422 "Analysis has no ready project revision" or reads no concepts.
  - New `SnapshotRegistry.ready_revision_for_collection`.
- 2026-11-28: T16 edits the repository-root `README.md`, which is not under version control, so its proof cannot cite a commit; its check passes in the working copy.
- 2026-11-28: Phase 2 committed as `202d356` (only this plan's hunks of `main.py`). T8–T11 pass at that commit. T12 stays open: its navigation and stem tests pass, but its usages test imports `main`, which fails on a clean checkout for the reason given for T2 and T4; record its proof with theirs.
- 2026-11-28 (before commit): Phase 2 T8–T12 implemented in the working tree. `tests/test_graph_identity.py` has 21 tests, all passing; each task's check passes with the source mounted. Full suite: 22 failed + 1 collection error. Against the run after Phase 1 the only new failures are two in `tests/test_guardrails.py`, a new file another session (Part G) is writing in the same folder; four order-dependent failures seen in one run (`test_knowledge_layer`, `test_remote_consent`, `test_tool_approvals`, and `test_navigation_tools` before its update) pass alone and in the rerun.
- 2026-11-28: behaviour changes in Phase 2:
  - CALLS expansion never runs without a collection, and a neighbour must be a node of the searched collection; edges without a collection still count between nodes of that collection.
  - Legacy `proj_knowledge_*` pairs no longer surface knowledge through the graph leg, because their `HAS_KNOWLEDGE` edges carry no collection. Their vectors are still searchable by name until data administration removes them.
  - Broad (unpinned) search skips `knowledge_snapshot_*`, and a pinned `knowledge_snapshot_*` needs its revision ready.
  - The grounding planner returns `sym_collection`; `main._answer_context` adds the sym leg on `has_sym` alone.
  - `sym_collection_exists` takes a collection name; `inspection.service.sym_collection_for` was removed; inspection HTTP answers 400 for a `stem`.
  - Navigation prefers the run's `revision_id` and otherwise picks only `sym_snapshot_*` graphs of the project.
  - Tests that encoded `sym_<stem>` behaviour were updated (`test_context_plan.py`, `test_hybrid_graph_legs.py`, `test_inspection*.py`, `test_navigation_tools.py`); the fake graph store in `test_hybrid_graph_legs.py` now applies the collection filters the Cypher applies.
- 2026-11-28: still keyed by file stem after Phase 2, not graph reads: the domain-model project id (`build_domain_model(..., project_id=stem)` in `main.get_domain_behavior_usages` and `index_domain_for_workspace` in `persist_for_bundle`) and `projects/knowledge_cache.py`. Phase 3 decides whether these move to the revision or stay as labels.
- 2026-11-28 (before commit): Phase 1 T1–T7 implemented in the working tree. Each task's check passes when run with the working tree mounted over `/app` (`docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest …`): `tests/test_graph_identity.py` has 14 tests, and the related suites (upload, inspection, inspection HTTP, data admin, analysis persistence, change impact, LSP indexer, telemetry persistence) pass. The full suite had 20 failures and 1 collection error, none new: the same session's baseline had 23 and 5. Record each proof at the commit that adds these files.
- 2026-11-28: behaviour changes in Phase 1:
  - `InspectionService.index` refuses to build a graph without a revision.
  - A revision graph whose write is incomplete raises rather than returning `indexed: False`, matching the existing revision path.
  - `POST /inspect/index` takes `project_id` + `revision_id` instead of `stem`.
  - Chat auto-grounding takes `project_id` + `revision_id` and reads the ready revision's graph without indexing it. The web app does not send `auto_inspect` today.
  - Code-index saves record the revision's index instead of re-parsing the workspace, so `_php_symbol_export` and `_index_sym_graph` were removed.
- 2026-11-28: still filename-keyed after Phase 1, belonging to Phase 2:
  - the read-only `stem` endpoints of `inspection/http.py`;
  - `rag/context_plan.py`;
  - `projects/knowledge_cache.py`;
  - the domain-concept project id taken from the file stem in `persist_for_bundle` (`index_domain_for_workspace`).

- 2026-11-28: the web app already requires a project id for uploads (@web/src/services/uploadIdentity.ts), so T1 changes only the direct API path.
- 2026-11-28: in orchestration, a job with snapshot identity already ingests into `snapshot_<key>` through `index_uploaded_snapshot`. So T5 records that collection rather than recreating it; a recreate would wipe the revision's index.