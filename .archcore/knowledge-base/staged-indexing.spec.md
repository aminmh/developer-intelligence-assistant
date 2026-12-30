---
title: "Staged Indexing: Usable First, Then References and Embeddings"
status: draft
tags:
  - "agent-tools"
  - "api"
  - "embeddings"
  - "frontend"
surface: runtime
---

## Purpose & Scope

Normative for when an indexed revision becomes usable, which indexing work continues afterwards, and who waits for it. Chat, agent tools, API contracts, assessment, impact analysis, the regression check and the Knowledge Base screen depend on it.

Not covered: how search ranks results (`code-search-with-keywords-and-embeddings`), how language servers find references (@.archcore/code-quality/external-static-analyzer-integrations.spec.md), and Runtime data.

## Surface

### Configuration

- `embeddingProvider` in @api/Python-Service/app/infra/settings_store.py gains the values `none` and `builtIn`. `EMBEDDING_PROVIDER` in `api/.env` sets the provider of an installation where nobody has chosen one in Settings.
- `run_timeout` and `enabled` per language in @api/Python-Service/app/config/lsps.yml keep their meaning.

### Limits and Health

- Stage records live beside `index_jobs` in @api/Python-Service/app/telemetry/registry.py: project, source reference, stage, state, done, total, seconds spent, attempts, error, and what the next run of the stage must know.
- A user stops and continues the stages through `cancel-index` and `continue-index` in @api/Python-Service/app/routers/revisions.py; the web server lets project operators and administrators do both.
- Progress is read through @api/Python-Service/app/telemetry/http.py and shown in @web/src/components/KnowledgeBaseView.vue.

### Modes and States

| Stage | Work | Runs |
|---|---|---|
| core | Parse, graph, chunks with keyword vectors, copied embeddings | Before `ready` |
| references | SCIP and language servers | After `ready`, first |
| embeddings | Chunks that still have no embedding | After `ready`, second |

A background stage is `pending`, `running`, `complete`, `partial`, `failed` or `skipped`. It is **finished** in the last four. A revision is **usable** when its registry state is `ready`.

Entry points: `index_source` and `SourceService.process_one` in @api/Python-Service/app/telemetry/source.py, `parse_and_index` in @api/Python-Service/app/index/indexing_service.py, `find_references` in @api/Python-Service/app/index/reference_stage.py, `make_embeddings` in @api/Python-Service/app/index/embedding_stage.py, and the events in @api/Python-Service/app/index/revision_hooks.py.

## Normative Behavior

1. WHEN the core stage runs, the index worker MUST store every chunk with its payload and keyword vector.
2. WHEN the core stage runs, the index worker MUST copy the embeddings of unchanged chunks from the project's earlier revisions.
3. WHILE the core stage runs, the index worker MUST NOT call a language server, or an embedding model that another program or service runs.
3a. WHEN the core stage runs with the provider `builtIn`, the index worker MUST make the missing embeddings in that stage. Rationale: 13,383 chunks take seconds, and the embeddings stage waits for the references. IF the model's files are missing, THEN the embeddings stage MUST be queued as for other providers.
4. WHEN the core stage completes, the registry MUST mark the revision `ready`.
5. WHEN a revision becomes `ready`, the registry MUST queue its references stage and then its embeddings stage.
6. WHILE a core stage is queued, the index worker MUST NOT start a background stage.
7. WHEN a core stage is queued during an embeddings stage, the index worker MUST pause that stage after the current request.
8. WHEN a core stage is queued during a references stage, the index worker MUST stop the language servers and store their partial export.
8a. WHEN a core stage is queued while the analyzer worker runs a SCIP or language-server job, the index worker MUST start the core stage and use that job's result in the stage's next run.
9. WHEN a paused stage starts again, the index worker MUST continue from its stored results.
10. The references stage MUST spend at most each language's `run_timeout` on that language across all its runs.
11. WHEN a run of the references stage ends, the index worker MUST add its definitions, edges and coverage to the revision's symbol graph.
11a. WHEN a run adds a definition that the parser already stored, the index worker MUST keep the parser's kind, lines and other properties. Rationale: SCIP may give only the line of the name, and has no kind `interface`.
11b. IF the analyzer worker fails and the API process cannot find the references either, THEN the next run MUST ask the analyzer worker again.
12. WHEN a language's coverage is complete, the index worker MUST remove that language's parser references from the revision's symbol graph.
12a. WHEN the parser references of a language were removed under clause 12, flow tracing MUST NOT count that language's unresolved parser references as gaps.
13. WHEN building the text to embed, the index worker MUST use parser facts only.
14. WHEN the embeddings stage runs, the index worker MUST embed only chunks that have no embedding.
14a. WHEN the embedding model refuses a text, the index worker MUST set that chunk aside with the reason and embed the others.
14b. WHEN only refused chunks are left, the index worker MUST end the embeddings stage as `partial` with the reason `refused_by_model`.
14c. IF the embedding model also refuses a short test text, THEN the index worker MUST fail the stage and set no chunk aside.
14d. WHEN the embedding model changes during a request, the index worker MUST discard that request's embeddings.
14e. WHEN a Cohere generation of a revision is published, the registry MUST mark that revision's embeddings stage `complete`.
15. WHEN the embedding provider is `none`, the registry MUST mark the embeddings stage `skipped` with the reason `no_embedding_model`.
15a. WHEN an unfinished embeddings stage runs while the provider is `none`, the index worker MUST end it with that reason and keep the embeddings that were made.
16. WHEN a working-tree revision becomes `ready`, the registry MUST mark its references stage `skipped`.
17. WHEN a newer working tree arrives, the index worker MUST stop the background stages of the older one.
18. WHEN a stage starts, advances or ends, the registry MUST record its state and its done and total counts.
19. WHILE a usable revision has an unfinished stage, the Knowledge Base MUST show it as usable with that stage's progress.
20. WHEN a user cancels a background stage, the registry MUST keep the revision `ready`.
20a. WHEN a user continues a revision whose stages a user cancelled, the registry MUST return those stages to `pending` with their stored results. Clause 10 counts the runs before and after together.
20b. WHEN a user continues a revision whose embeddings stage ended with `no_embedding_model`, the registry MUST return that stage to `pending`, unless the provider is `none` or `cohere`. Rationale: Cohere has a rebuild of its own. Choosing a provider alone starts nothing, because it could start hours of work for every old revision.
20b-1. The registry MUST NOT continue a stage that ended for a reason other than `cancelled` or `no_embedding_model`, or a revision that is not `ready`.
20c. WHILE a usable revision has a stage that a user cancelled, the Knowledge Base MUST offer to continue it.
20d. WHILE clause 20b allows it, the Knowledge Base MUST offer to add embeddings, also while the references stage runs.
21. WHEN removal of a revision is requested, the index worker MUST stop that revision's background stage.
22. (Dropped on 2026-12-29: nothing would listen to an event `references_ready`.)
23. (Dropped on 2026-12-29: the release gate and its automatic check were removed on 2026-12-27.)
24. WHILE a revision has an unfinished stage, the assessment precheck MUST block assessment with status `index_improving`.
25. WHILE a revision's references stage is unfinished, the impact service MUST report partial coverage with reason `references_pending`.
25a. WHEN a revision's references stage failed or was stopped, the impact service MUST report partial coverage with reason `references_failed` or `references_stopped`.
26. WHILE the references of the base or the candidate are missing for a reason in clause 25 or 25a, the regression check MUST report its module dependency comparison as unavailable with that reason. Rationale: a graph with a language server's edges and one without always differ.

## Constraints & Invariants

- One index worker MUST run all stages. Rationale: python_api has a 1,536 MB limit by default and peaked at 1,132 MB with one phpactor.
- A background stage MUST NOT change source, chunk text, chunk identity or revision identity.
- An embedding made from the former text of an unchanged chunk, which also named language-server references, MUST count as that chunk's embedding. Rationale: otherwise each project would embed those chunks again once.
- A Cohere generation MUST be published only with all its embeddings, so an upload that writes one makes them before `ready`.
- The point count of a usable revision MUST equal its chunk count, with or without embeddings.
- A revision indexed before this contract MUST count as having finished stages.
- Modules MUST learn about stages through @api/Python-Service/app/index/revision_hooks.py. Rationale: the core imports no module.

## Failure Behavior

1. IF the core stage fails, THEN the registry MUST mark the revision `failed` and queue no background stage.
2. IF the references stage fails, THEN the registry MUST mark that stage `failed` and keep the revision `ready` with its parser references. The registry tries it again after the pause of rule 4.
3. IF the embedding model fails, THEN the index worker MUST keep the embeddings already stored.
4. IF the embeddings stage fails, THEN the registry MUST queue it again after the growing pause that failed index jobs use.
5. IF the API restarts during a background stage, THEN the registry MUST return that stage to `pending`.
6. IF the embedding model changed since the revision's first embeddings were made, THEN the index worker MUST fail the embeddings stage with an instruction to index the revision again.

## Conformance

An implementation conforms when it satisfies every clause, constraint and failure rule above.

Example: Given a first index of a PHP project on a machine without a GPU, When the core stage ends, Then chat answers from keyword search while the Knowledge Base shows "References: running" and "Embeddings: 0 of 13,383".

Check map (tests are new unless the file already exists):

- 1: test_index_stages.py::test_core_stores_every_chunk_with_keywords
- 2: test_index_stages.py::test_only_missing_embeddings_are_made and ::test_core_copies_an_embedding_made_from_the_former_text
- 3: test_index_stages.py::test_core_calls_no_embedding_model and test_telemetry_source.py::test_git_snapshots_index_non_php_languages_with_the_shared_pipeline
- 4: test_index_stages.py::test_core_marks_ready_and_queues_embeddings
- 5: test_reference_stage.py::test_ready_queues_references_then_embeddings
- 6: test_index_stages.py::test_queued_core_runs_before_background
- 7: test_index_stages.py::test_core_pauses_embeddings_and_a_paused_stage_continues
- 8: test_reference_stage.py::test_core_stops_language_servers_and_stores_export
- 8a: test_reference_stage.py::test_a_worker_job_goes_on_while_core_runs
- 9: test_index_stages.py::test_core_pauses_embeddings_and_a_paused_stage_continues
- 10: test_reference_stage.py::test_run_timeout_spans_runs and test_lsp_indexer.py::test_run_timeout_counts_the_time_of_earlier_runs
- 11: test_reference_stage.py::test_partial_coverage_adds_references_and_keeps_the_parsers
- 11a: test_reference_stage.py::test_what_the_parser_knows_of_a_definition_stays
- 11b: test_reference_stage.py::test_a_worker_that_was_down_is_asked_again and ::test_a_run_begun_here_goes_on_here_after_the_worker_failed
- 12: test_reference_stage.py::test_complete_coverage_replaces_parser_references
- 12a: test_code_quality_flow_tracing.py::test_a_call_the_language_server_resolved_is_no_gap
- 13: test_index_stages.py::test_core_copies_an_embedding_made_from_the_former_text
- 14: test_index_stages.py::test_only_missing_embeddings_are_made
- 14a, 14b: test_index_stages.py::test_a_refused_text_does_not_keep_the_others_from_their_embeddings
- 14c: test_index_stages.py::test_a_model_that_refuses_everything_blames_no_text
- 14d: test_index_stages.py::test_a_model_switched_during_a_request_labels_nothing
- 14e: test_index_stages.py::test_a_published_cohere_generation_finishes_the_embeddings
- 15: test_index_stages.py::test_provider_none_skips_embeddings
- 15a: test_index_stages.py::test_provider_none_ends_embeddings_that_were_under_way
- 16: test_working_tree.py::test_working_tree_skips_references
- 17: test_working_tree.py::test_newer_tree_stops_background_stages
- 18: test_index_stages.py::test_progress_is_recorded
- 19: web/tests/knowledgeBaseStages.test.ts
- 20: test_index_stages.py::test_cancel_keeps_ready
- 20a: test_index_stages.py::test_a_stopped_stage_is_continued_only_when_asked and test_reference_stage.py::test_a_stopped_revision_goes_on_where_it_stopped
- 20b: test_index_stages.py::test_provider_none_skips_embeddings
- 20b-1: test_index_stages.py::test_a_stopped_stage_is_continued_only_when_asked and ::test_continue_route_reports_what_it_did
- 20d: web/tests/knowledgeBaseStages.test.ts
- 20c: web/tests/knowledgeBaseStages.test.ts and web/tests/codeQualityGitSource.test.ts
- 21: test_revision_removal_hooks.py::test_removal_stops_background_stage
- 24: test_assessment_index_readiness.py::test_unfinished_stage_blocks
- 25, 25a: test_impact_route.py::test_references_pending_is_partial
- 26: test_regression_structure_diff.py::test_structure_is_not_compared_while_references_are_missing
- F1: test_index_stages.py::test_core_failure_queues_nothing
- F2: test_reference_stage.py::test_references_failure_keeps_ready_and_parser_references
- F3: test_index_stages.py::test_embedding_failure_keeps_stored
- F4: test_failed_index_backoff.py::test_embeddings_stage_backs_off
- F5: test_index_stages.py::test_restart_requeues_stage
- F6: test_index_stages.py::test_embeddings_of_two_models_are_never_mixed

## Open Questions

- Should a user be able to start an assessment before the stages finish, with that recorded in the report? Clause 24 says no, so that scores stay comparable. On the measured desktop this means waiting as long as today. (owner: user)
