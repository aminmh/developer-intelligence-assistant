---
title: "Make a Project Usable Within Minutes on CPU-Only Machines"
status: draft
tags:
  - "agent-tools"
  - "api"
  - "embeddings"
  - "frontend"
---

## Goal

A project indexed on a machine without a GPU or a cloud embedding model answers questions within minutes, and improves in the background. Decision and measurements: @.archcore/knowledge-base/revisions-become-usable-before-language-servers-and-embeddings.adr.md.

Order of the phases: keyword search comes first because it is useful alone (search works when the embedding model is down) and because it tests the main assumption, that keywords are good enough on PHP, before the larger change to indexing.

## Tasks

Run the Python checks from `api/` in the API checkout.

State on 2026-12-29: T1 to T20 are committed on branch `feature/keyword-search`, and each task's check passes on that commit. The branch is pushed as pull request 212 and not merged. T26 and T27 are not committed. The gate after Phase 1 is missed without T7 and borderline with it; see Phase 1 Measurement. For Phase 2 see Phase 2 Trial, for Phase 3 see Phase 3 Trial.

### Phase 1: Keyword search beside embeddings

1. [x] T1 Write the tokenizer that turns code and questions into keyword vectors

   - files: @api/Python-Service/app/index/keywords.py @api/Python-Service/app/tests/test_keyword_search.py
   - covers: code-search-with-keywords-and-embeddings#1-3
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_keyword_search.py -k "keyword_vector or identifiers or script"` passes
   - proof: `pytest tests/test_keyword_search.py -k "keyword_vector or identifiers or script"` @ 4252f6b3

2. [x] T2 Read stored embeddings in both the unnamed and the `dense` layout

   - files: @api/Python-Service/app/index/llamaindex_layer.py @api/Python-Service/app/index/embedding_rebuild.py @api/Python-Service/app/tests/test_vector_reuse.py
   - covers: code-search-with-keywords-and-embeddings#13
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_vector_reuse.py -k layouts` passes
   - note: before T3, because `_reusable_vectors` skips every record whose vector is a dict, which is how Qdrant returns points once a named vector exists; without this, reuse stops silently
   - proof: `pytest tests/test_vector_reuse.py -k layouts` @ 4252f6b3

3. [x] T3 Store a keyword vector and its tokenizer version with every chunk

   - files: @api/Python-Service/app/index/llamaindex_layer.py @api/Python-Service/app/index/embedding_rebuild.py @api/Python-Service/app/tests/test_keyword_search.py
   - covers: code-search-with-keywords-and-embeddings#1, code-search-with-keywords-and-embeddings#4
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_keyword_search.py -k "stored or tokenizer"` passes
   - proof: `pytest tests/test_keyword_search.py -k "stored or tokenizer"` @ 4252f6b3

4. [x] T4 Combine keyword and embedding hits in `hybrid_retrieve`

   - files: @api/Python-Service/app/index/llamaindex_layer.py @api/Python-Service/app/code_quality/rule_code.py @api/Python-Service/app/tests/test_keyword_search.py @api/Python-Service/app/tests/test_hybrid_graph_legs.py @api/Python-Service/app/tests/test_code_quality_rule_assist.py
   - covers: code-search-with-keywords-and-embeddings#5-9, code-search-with-keywords-and-embeddings#12
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_keyword_search.py tests/test_hybrid_graph_legs.py -k "both or fused or match or old_collection"` passes
   - note: fused scores are scaled to 0..1, so `_graph_neighbour_score` stays as it is; rule suggestions compared `score` with 0.55 and now use `similarity`
   - proof: `pytest tests/test_keyword_search.py tests/test_hybrid_graph_legs.py -k "both or fused or match or old_collection"` @ 4252f6b3

5. [x] T5 Answer from keywords when the query cannot be embedded, and accept that in assessment

   - files: @api/Python-Service/app/index/llamaindex_layer.py @api/Python-Service/app/code_quality/semantic_context.py @api/Python-Service/app/tests/test_keyword_search.py @api/Python-Service/app/tests/test_code_quality_semantic_context.py @api/Python-Service/app/tests/test_retrieval_trace.py
   - covers: code-search-with-keywords-and-embeddings#11, code-search-with-keywords-and-embeddings#14, code-search-with-keywords-and-embeddings#F1-F3
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_keyword_search.py tests/test_code_quality_semantic_context.py tests/test_retrieval_trace.py -k "keyword_only or embedding_failure or without_words or qdrant_unavailable"` passes
   - proof: `pytest tests/test_keyword_search.py tests/test_code_quality_semantic_context.py tests/test_retrieval_trace.py -k "keyword_only or embedding_failure or without_words or qdrant_unavailable"` @ 4252f6b3

6. [x] T6 Write a script that scores keyword, embedding and combined search on an indexed revision

   - files: @api/Python-Service/scripts/retrieval_eval.py @api/Python-Service/app/tests/test_retrieval_eval.py
   - covers: none
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_retrieval_eval.py` passes
   - note: takes docblock questions made from the revision and a file of hand-written questions, and reports the top-1, top-5 and top-10 rates per search
   - proof: `pytest tests/test_retrieval_eval.py` @ 4252f6b3

7. [x] T7 Ask the external model for likely names of the code and search for them too

   - files: @api/Python-Service/app/index/code_names.py @api/Python-Service/app/index/llamaindex_layer.py @api/Python-Service/app/rag/http.py @api/Python-Service/scripts/retrieval_eval.py @api/Python-Service/app/tests/test_code_names.py @api/Python-Service/app/tests/test_keyword_search.py @api/Python-Service/app/tests/test_hybrid_answer_path.py
   - covers: code-search-with-keywords-and-embeddings#16-17, code-search-with-keywords-and-embeddings#F4
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_names.py tests/test_keyword_search.py tests/test_hybrid_answer_path.py -k "names"` passes
   - note: added after the first measurement, at the user's choice
   - proof: `pytest tests/test_code_names.py tests/test_keyword_search.py tests/test_hybrid_answer_path.py -k names` @ 4252f6b3

### Phase 2: Embeddings after the revision is usable

Expanded on 2026-12-29, before Phase 1 has proofs, because the user chose to go on with keyword search as it is. Language servers and SCIP stay in the core stage until Phase 3, so clauses 3 and 5 are covered here for embeddings only.

1. [x] T8 Record the embeddings stage of each revision in the registry

   - files: @api/Python-Service/app/telemetry/registry.py @api/Python-Service/app/tests/test_index_stages.py @api/Python-Service/app/tests/test_failed_index_backoff.py @api/Python-Service/app/tests/test_working_tree.py
   - covers: staged-indexing#4-7, staged-indexing#17-18, staged-indexing#20, staged-indexing#F1, staged-indexing#F4-F5
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_index_stages.py tests/test_failed_index_backoff.py tests/test_working_tree.py` passes
   - proof: `pytest tests/test_index_stages.py tests/test_failed_index_backoff.py tests/test_working_tree.py` @ 4252f6b3

2. [x] T9 Store chunks without an embedding, with the text to embed made from parser facts

   - files: @api/Python-Service/app/index/llamaindex_layer.py @api/Python-Service/app/telemetry/source.py @api/Python-Service/app/index/indexing_service.py @api/Python-Service/app/pipelines/orchestrator.py @api/Python-Service/app/tests/test_index_stages.py @api/Python-Service/app/tests/test_vector_reuse.py
   - covers: staged-indexing#1-3, staged-indexing#13
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_index_stages.py tests/test_vector_reuse.py -k "core or embedded_text"` passes
   - proof: `pytest tests/test_index_stages.py tests/test_vector_reuse.py -k "core or embedded_text"` @ 4252f6b3

3. [x] T10 Make the missing embeddings in short runs of the index worker

   - files: @api/Python-Service/app/index/embedding_stage.py @api/Python-Service/app/telemetry/source.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_index_stages.py
   - covers: staged-indexing#7, staged-indexing#9, staged-indexing#14, staged-indexing#18, staged-indexing#F3
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_index_stages.py -k "missing or paused or stored or pauses"` passes
   - proof: `pytest tests/test_index_stages.py -k "missing or paused or stored or pauses"` @ 4252f6b3

4. [x] T11 Stop the background stage when its revision is removed

   - files: @api/Python-Service/app/index/revision_removal.py @api/Python-Service/app/telemetry/registry.py @api/Python-Service/app/tests/test_revision_removal_hooks.py
   - covers: staged-indexing#21
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_revision_removal_hooks.py -k background` passes
   - proof: `pytest tests/test_revision_removal_hooks.py -k background` @ 4252f6b3

5. [x] T12 Report embedding coverage in search and in the chat answer

   - files: @api/Python-Service/app/index/llamaindex_layer.py @api/Python-Service/app/index/revision_source.py @api/Python-Service/app/rag/answer_service.py @api/Python-Service/app/tests/test_retrieval_trace.py @api/Python-Service/app/tests/test_hybrid_answer_path.py
   - covers: code-search-with-keywords-and-embeddings#10, code-search-with-keywords-and-embeddings#15
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_retrieval_trace.py tests/test_hybrid_answer_path.py -k "coverage or improving"` passes
   - proof: `pytest tests/test_retrieval_trace.py tests/test_hybrid_answer_path.py -k "coverage or improving"` @ 4252f6b3

6. [x] T13 Block assessment while a stage is unfinished

   - files: @api/Python-Service/app/code_quality/index_readiness.py @api/Python-Service/app/tests/test_assessment_index_readiness.py
   - covers: staged-indexing#24
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_assessment_index_readiness.py` passes
   - proof: `pytest tests/test_assessment_index_readiness.py` @ 4252f6b3

7. [x] T14 Show the stage's progress and a way to stop it on the Knowledge Base screen

   - files: @api/Python-Service/app/telemetry/http.py @web/src/composables/useProjectScope.ts @web/src/utils/indexStages.ts @web/src/components/KnowledgeBaseView.vue @web/tests/knowledgeBaseStages.test.ts
   - covers: staged-indexing#19
   - done when: `npx tsx --test tests/knowledgeBaseStages.test.ts` passes in `web/`
   - proof: `tsx --test tests/knowledgeBaseStages.test.ts` @ 4252f6b3

### Phase 3: Language servers and SCIP after the revision is usable

Expanded on 2026-12-29, before Phase 2 has proofs, because the user asked to start it ("Move language servers and SCIP to the background; no commit yet"). Clauses 22 and 23 are dropped: the release gate they protected was removed on 2026-12-27.

1. [x] T15 Queue a references stage before the embeddings stage, and run SCIP and language servers there

   - files: @api/Python-Service/app/index/reference_stage.py @api/Python-Service/app/telemetry/registry.py @api/Python-Service/app/telemetry/source.py @api/Python-Service/app/tests/test_reference_stage.py
   - covers: staged-indexing#5, staged-indexing#16, staged-indexing#F2
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_reference_stage.py tests/test_working_tree.py` passes
   - proof: `pytest tests/test_reference_stage.py tests/test_working_tree.py` @ 4252f6b3

2. [x] T16 Remove language servers and SCIP from every path that runs before `ready`

   - files: @api/Python-Service/app/telemetry/source.py @api/Python-Service/app/index/indexing_service.py @api/Python-Service/app/index/embedding_rebuild.py @api/Python-Service/app/pipelines/orchestrator.py @api/Python-Service/app/index/llamaindex_layer.py @api/Python-Service/app/tests/test_index_stages.py
   - covers: staged-indexing#3, staged-indexing#13
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_index_stages.py tests/test_telemetry_source.py tests/test_vector_reuse.py` passes
   - note: the embedded text is then `build_embeddable_text` as before this plan, so `EMBEDDABLE_TEXT_FORMAT` stays correct
   - proof: `pytest tests/test_index_stages.py tests/test_telemetry_source.py tests/test_vector_reuse.py` @ 4252f6b3

3. [x] T17 Stop a language-server run when a job waits, and continue it within its remaining time

   - files: @api/Python-Service/app/lsp/indexer.py @api/Python-Service/app/lsp/registry.py @api/Python-Service/app/lsp/jobs.py @api/Python-Service/app/lsp/export_store.py @api/Python-Service/app/tests/test_lsp_indexer.py @api/Python-Service/app/tests/test_reference_stage.py
   - covers: staged-indexing#8-10
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_lsp_indexer.py tests/test_lsp_jobs.py tests/test_reference_stage.py` passes
   - proof: `pytest tests/test_lsp_indexer.py tests/test_lsp_jobs.py tests/test_reference_stage.py` @ 4252f6b3

4. [x] T18 Add found definitions and edges to the existing symbol graph

   - files: @api/Python-Service/app/inspection/service.py @api/Python-Service/app/inspection/graph.py @api/Python-Service/app/tests/test_reference_stage.py @api/Python-Service/app/tests/test_neo4j_integration.py
   - covers: staged-indexing#11-12
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_reference_stage.py tests/test_inspection.py` passes
   - proof: `pytest tests/test_reference_stage.py tests/test_inspection.py` @ 4252f6b3

5. [x] T19 Report unfinished references in change impact and in the regression check

   - files: @api/Python-Service/app/inspection/impact_service.py @api/Python-Service/app/regression/structure_diff.py @api/Python-Service/app/tests/test_impact_route.py @api/Python-Service/app/tests/test_regression_structure_diff.py
   - covers: staged-indexing#25-26
   - note: a revision with language-server edges compared with one without would show dependencies as removed
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_impact_route.py tests/test_regression_structure_diff.py` passes
   - proof: `pytest tests/test_impact_route.py tests/test_regression_structure_diff.py` @ 4252f6b3

6. [x] T20 Show the references stage on the Knowledge Base screen and in chat answers

   - files: @web/src/utils/indexStages.ts @web/src/components/KnowledgeBaseView.vue @web/tests/knowledgeBaseStages.test.ts @api/Python-Service/app/rag/answer_service.py
   - covers: staged-indexing#19
   - done when: `npx tsx --test tests/knowledgeBaseStages.test.ts` passes in `web/`
   - proof: `tsx --test tests/knowledgeBaseStages.test.ts` @ 4252f6b3

### Phase 4: Run without an embedding model, and document it

Expanded on 2026-12-29, after Phase 3 was proven.

1. [x] T21 Accept the provider `none` and make every embedding caller work without a model

   - files: @api/Python-Service/app/infra/settings_store.py @api/Python-Service/app/infra/settings.py @api/Python-Service/app/index/embeddings.py @api/Python-Service/app/index/llamaindex_layer.py @api/Python-Service/app/rag/router.py @api/Python-Service/app/code_quality/rule_search.py @api/Python-Service/app/code_quality/rule_code.py @api/Python-Service/app/telemetry/aggregation.py @api/Python-Service/app/telemetry/sentry/store.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_no_embedding_model.py
   - covers: code-search-with-keywords-and-embeddings#18-20
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_no_embedding_model.py` passes
   - proof: `pytest tests/test_no_embedding_model.py` @ 81c6dd61

2. [x] T22 Skip the embeddings stage without a model, and make the embeddings later on request

   - files: @api/Python-Service/app/telemetry/registry.py @api/Python-Service/app/index/embedding_stage.py @api/Python-Service/app/routers/revisions.py @api/Python-Service/app/tests/test_index_stages.py
   - covers: staged-indexing#15, staged-indexing#15a, staged-indexing#20b, staged-indexing#20b-1
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_index_stages.py -k provider_none` passes
   - proof: `pytest tests/test_index_stages.py -k provider_none` @ 81c6dd61

3. [x] T23 Offer `none` in Settings and "Add embeddings" on the Knowledge Base screen

   - files: @web/src/types.ts @web/src/components/config/ExternalModelCard.vue @web/src/components/config/LlmProvidersCard.vue @web/src/utils/indexStages.ts @web/src/components/KnowledgeBaseView.vue @web/tests/knowledgeBaseStages.test.ts
   - covers: staged-indexing#20d
   - done when: `npx tsx --test tests/knowledgeBaseStages.test.ts` passes in `web/`
   - proof: `tsx --test tests/knowledgeBaseStages.test.ts` @ 81c6dd61

4. [x] T24 Let the installer leave out the local embedding model

   - files: @scripts/installer/config.py @scripts/installer/cli.py @scripts/installer/verify.py @scripts/installer/system.py @api/docker-compose.yml @api/.env.example @scripts/installer/tests/test_embedding_choice.py @tests/installer/test_config.py
   - covers: resumable-local-installer#17-18
   - done when: `python3 -m unittest discover -s scripts/installer/tests` passes
   - proof: `python3 -m unittest discover -s scripts/installer/tests` @ 81c6dd61

5. [x] T25 Write the guide page about indexing without a GPU or a cloud model

   - files: none in this branch; `indexing-without-gpu.html` is written on branch `docs/guide-no-embedding-model`, made from `gh-pages`
   - covers: none
   - done when: the page opens from the guide's index and menu, and reads well at phone width
   - proof: page, index card and menu opened in a browser at 1,100 and 375 pixels, on branch `docs/guide-no-embedding-model` @ 913b90bf

### Phase 5: Measure a small CPU embedding model

Expanded on 2026-12-29. The user chose `blink-code-16M` in place of `potion-code-16M`. Its publisher, minishlab, calls it the successor of `potion-code-16M-v2` and reports 46.8 against 38.8 for `potion-code-16M` on the CoIR benchmark. It is a table of 62,500 word pieces with 256 numbers each (64 MB, MIT licence): a text's embedding is the average of its pieces, so no neural network runs.

1. [x] T26 Let the evaluation script embed a revision again with the static model

   - files: @api/Python-Service/scripts/retrieval_eval.py @api/Python-Service/app/tests/test_retrieval_eval.py
   - covers: none
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_retrieval_eval.py` passes
   - note: Phase 6 replaced the script's own reader and its `--static-model` option: with `EMBEDDING_PROVIDER=builtIn` the script embeds every chunk with the product code
   - proof: `pytest tests/test_retrieval_eval.py` @ 20c7eabb

2. [x] T27 Measure `blink-code-16M` against `bge-m3` on the same revision and questions

   - files: none; the results are in Phase 5 Measurement
   - covers: none
   - done when: Phase 5 Measurement gives the speed and the top-10 rates of both models, and the user has decided whether DIA offers the model
   - proof: Phase 5 Measurement and its decision, repeated by `retrieval_eval.py` with product code @ 20c7eabb

### Phase 6: Offer the small model as the built-in choice

Expanded on 2026-12-29, after the user decided to build it fully. The setting's value is `builtIn`.

1. [x] T28 Run `blink-code-16M` inside the API process as the provider `builtIn`

   - files: @api/Python-Service/app/index/static_model.py @api/Python-Service/app/index/embeddings.py @api/Python-Service/app/infra/settings_store.py @api/Python-Service/Dockerfile @api/THIRD_PARTY_NOTICES.md
   - covers: code-search-with-keywords-and-embeddings#22, code-search-with-keywords-and-embeddings#23
   - done when: `python -m pytest tests/test_built_in_model.py` passes in the API image
   - proof: `pytest tests/test_built_in_model.py` @ 20c7eabb

2. [x] T29 Make the built-in model's embeddings in the core stage

   - files: @api/Python-Service/app/index/llamaindex_layer.py @api/Python-Service/app/telemetry/registry.py
   - covers: staged-indexing#3a
   - done when: `python -m pytest tests/test_built_in_model.py tests/test_index_stages.py` passes
   - proof: `pytest tests/test_built_in_model.py tests/test_index_stages.py` @ 20c7eabb

3. [x] T30 Search the guessed names in both searches with equal weights

   - files: @api/Python-Service/app/index/llamaindex_layer.py
   - covers: code-search-with-keywords-and-embeddings#24
   - done when: `python -m pytest tests/test_built_in_model.py tests/test_keyword_search.py` passes, and `retrieval_eval.py` gives the rates of Phase 5 with product code
   - proof: `pytest tests/test_built_in_model.py tests/test_keyword_search.py`, and 78.8% in Phase 6 Measurement @ 20c7eabb

4. [x] T31 Ask for names in assessment, data checks and the search endpoint

   - files: @api/Python-Service/app/code_quality/semantic_context.py @api/Python-Service/app/data_checks/evidence.py @api/Python-Service/app/main.py
   - covers: code-search-with-keywords-and-embeddings#16a, code-search-with-keywords-and-embeddings#16b
   - done when: `python -m pytest tests/test_code_quality_semantic_context.py tests/test_code_names.py` passes
   - proof: `pytest tests/test_code_quality_semantic_context.py tests/test_code_names.py` @ 20c7eabb

5. [x] T32 Measure question routing and rule suggestions with the built-in model, and set their limits

   - files: @api/Python-Service/app/rag/router.py @api/Python-Service/app/code_quality/rule_code.py @api/Python-Service/app/code_quality/rule_search.py
   - covers: code-search-with-keywords-and-embeddings#25, code-search-with-keywords-and-embeddings#26
   - done when: Phase 6 Measurement gives the rates, and `python -m pytest tests/test_built_in_model.py` passes
   - proof: Phase 6 Measurement and `pytest tests/test_built_in_model.py` @ 20c7eabb

6. [x] T33 Offer the choice in the installer, in Settings and in the guide

   - files: @scripts/installer/config.py @scripts/installer/cli.py @scripts/installer/verify.py @web/src/components/config/ExternalModelCard.vue @web/src/components/config/LlmProvidersCard.vue @web/tests/embeddingChoice.test.ts
   - covers: resumable-local-installer#17, resumable-local-installer#18a
   - done when: the installer tests and the web tests show no new failures, and the guide page describes the choice
   - note: the guide page is de7042fd on branch `docs/guide-no-embedding-model`
   - proof: `python3 -m unittest discover -s scripts/installer/tests`, the same for `tests/installer`, and `tsx --test tests/embeddingChoice.test.ts` @ 20c7eabb

## Phase 1 Measurement

`retrieval_eval.py` on `skiplanner-api` (13,383 chunks, `bge-m3`, i7-11700), 2026-12-29. Share of questions with the expected code in the top 10:

| Questions | Keywords | Embeddings | Combined |
|---|---|---|---|
| 140 from doc comments | 62.1% | 42.9% | 56.4% |
| 66 hand-written | 37.9% | 75.8% | 80.3% |
| of these, 26 in the project's words | 88.5% | 84.6% | 96.2% |
| of these, 22 in other words | 4.5% | 59.1% | 59.1% |
| of these, 18 in Persian | 5.6% | 83.3% | 83.3% |

With names guessed by the external model (T7, `hosted_vllm/on-prem`, about 0.5 to 0.9 seconds per question), top 10. The answers vary between runs, so the range over the runs is given:

| Hand-written questions | Runs | Keywords | Keywords and names | Combined | Combined with names |
|---|---|---|---|---|---|
| 36 used to choose the settings | 5 | 44% | 72 to 81% | 83% | 86 to 92% |
| 30 held back | 3 | 30% | 60 to 63% | 77% | 77 to 80% |
| all 66, one run through the product code | 1 | 37.9% | 66.7% | 80.3% | 84.8% |

- Gate: without names, keywords alone miss 65% on both sets. With names they reach it on all 66 hand-written questions, but not on the 30 held back. Combined search is not below `bge-m3` in the top 10 of any set. On 2026-12-29 the user chose to go on with Phase 2 and accept keyword search as it is.
- The doc comments were not measured with names: they are source text, and `skiplanner-api` has no recorded consent for the external model on the machine that ran the model.
- Names help only where chat uses the external model. Assessment, data checks and chat with a local model keep the figures of the first table.
- What names still miss is mostly another word for the same thing, such as customer for client or label for tag.
- Keywords work when a question uses the code's words. They cannot answer a question in other words or in another language.
- Limits: the agent wrote the hand-written questions, not the team. The fusion weight, the name weight and the filler words were chosen on the doc comments and 36 of the 66 questions; on the other 30, keywords found 30.0%, embeddings 70.0% and combined 76.7%.

## Phase 5 Measurement

`blink-code-16M` (revision `7cdb3535`) against `bge-m3` on 2026-12-29: `skiplanner-api` with 13,383 chunks, i7-11700, keyword format 2. The API image read the model without a new dependency.

Speed:

| | `blink-code-16M` | `bge-m3` in Ollama |
|---|---|---|
| All 13,383 chunks | 3.8 seconds on one core, 1.3 on all | 1.6 to 2.4 hours, projected |
| Memory | about 200 MiB more in the process that embeds | in Ollama, not measured here |
| Model file | 64 MB | not measured here |

Share of questions with the expected code in the top 10. "Names" are the names guessed by the external model (T7). "Shipped" is the product's search today: names go to the keyword search only, and keywords weigh half as much as embeddings.

| Search | 66 hand-written | in the project's words (26) | in other words (22) | in Persian (18) | 30 held back |
|---|---|---|---|---|---|
| Keywords | 37.9% | 88.5% | 4.5% | 5.6% | 30.0% |
| `blink` alone | 45.5% | 92.3% | 18.2% | 11.1% | 50.0% |
| `blink` combined, shipped | 47.0% | 100% | 13.6% | 11.1% | 46.7% |
| `bge-m3` combined, shipped | 80.3% | 96.2% | 59.1% | 83.3% | 76.7% |
| Keywords with names | 66.7% | 84.6% | 45.5% | 66.7% | 60.0% |
| `blink` combined with names, shipped | 45.5% | 88.5% | 22.7% | 11.1% | 43.3% |
| `blink` combined, names in both searches, equal weights | 78.8% | 92.3% | 54.5% | 88.9% | 73.3% |
| `bge-m3` combined with names, shipped | 84.8% | 96.2% | 68.2% | 88.9% | 80.0% |

140 questions from doc comments, without names, shipped: keywords 65.7%; `blink` alone 23.6% and combined 37.1%; `bge-m3` alone 42.9% and combined 57.9%.

- With the product as it is, `blink` must not be offered: with names it lowers keyword search from 66.7% to 45.5%, because the weights were chosen for `bge-m3`.
- With names in both searches and equal weights it adds to keywords with names: 9 questions gained and 1 lost of 66 (sign test, p = 0.02). On the 30 held back it is 5 gained and 1 lost, too few to be sure (p = 0.22). The setting was chosen on the other 36.
- It is then not clearly worse than `bge-m3` with names: 4 gained and 8 lost of 66 (p = 0.39). This does not show that they are equal.
- Without the external model it does not replace `bge-m3`: questions in other words or in Persian mostly fail.
- Splitting names such as `redeemGiftCode` into words, or embedding less text, did not help clearly.
- `bge-m3` with names in both searches: 86.4% against 84.8%, no clear difference.
- Limits: one PHP project, questions written by the agent, one set of guessed names, and the names setting was measured by a trial script and not by product code. Doc comments were not tried with equal weights.

Recommendation: offer `blink` as the built-in choice for machines without a GPU when an external model answers chat, with names in both searches and equal weights. Keep `bge-m3` as the better choice where hours of background work are acceptable, and `none` where no external model is used.

Decision (user, 2026-12-29): offer it, with the search, assessment, data checks, routing, installer and guide changes of Phase 6.

## Phase 6 Measurement

The provider `builtIn` with product code on 2026-12-29: `skiplanner-api` with 13,383 chunks, i7-11700.

Trial of the real app process with its 1,536 MB limit, in throwaway stores:

- Usable after 44 seconds, with all 13,383 embeddings.
- Memory: at most 913 MiB. The trial ended while references were still being made.
- `/search-all` gave the expected code among 5 hits for 44 of 66 questions with names and 26 of 66 without. 95% of the calls took at most 141 ms. The names were given by the external model before the trial, so its 0.5 to 0.9 seconds are not in that time.
- **Test embedding** accepted the model, and the Dockerfile step fetched and checked its files.

Chat search with names: the expected code in the top 10 for 78.8% of the 66 questions, as in Phase 5. Without names: 43.9%. The 140 questions from doc comments, without names: keywords 65.7%, combined 50.7%.

Question routing, without a local chat model. 48 questions about the project in English and 18 in Persian must not go to small talk:

| | `bge-m3` | `builtIn` by similarity | fixed words |
|---|---|---|---|
| Accepted route, 32 labelled English | 27 | 14 | 17 |
| Accepted route, 16 labelled Persian | 13 | 0 | 7 |
| Sent to small talk, 48 English | 2 | 45 | 0 |
| Sent to small talk, 18 Persian | 0 | 18 | 0 |

No limit makes the built-in model usable here, so fixed words decide.

Link suggestions, for 20 rules that have code and 15 that have none:

| | Right code suggested, 12 English | Right code suggested, 8 Persian | Suggestions for the 15 without code |
|---|---|---|---|
| `bge-m3`, limit 0.55 | 5 | 3 | 0 |
| `builtIn`, rule text only, limit 0.40 | 4 | 0 | 0 |
| `builtIn` with names, limit 0.40 | 6 | 5 | 1 |
| `builtIn` with names, limit 0.45 | 5 | 1 | 0 |

Rule search in chat keeps its limit of 0.35. The built-in model found the rule for 9 of 12 English and 5 of 8 Persian questions, and for 0 of 8 when question and rule were in different languages. `bge-m3` found all of them. The guide says so.

- Limits: one PHP project. The agent wrote the questions and the rules, and the suggestion limit was chosen on the same rules that it was measured on.
- Not tried: a real installation with the answer `built-in`, the Settings screen in a browser (component tests only), and an assessment or a drafted data check with the external model.

## Phase 3 Trial

Measured on 2026-12-29 on the same desktop, in throwaway stores, with the API's 1,536 MB limit. Two smaller trials ran at the same time, so the times are upper bounds.

- First index of `skiplanner-api` (13,338 chunks): usable after 39 seconds. The acceptance limit is 3 minutes.
- A new commit that arrived while language servers ran: its indexing started 3.7 seconds later, and it was usable 39 seconds after it arrived. The older revision's stage continued afterwards from its stored export.
- Memory: at most 1,293 MiB.
- Same result as before: on 122 PHP files whose language-server run completes, the old and the new order give the same 1,757 edges, with the same origins, files and lines. Nodes now also keep the parser's `visibility`. Usable after 7.6 instead of 189 seconds.
- `run_timeout` was set to 200 seconds in the full trial, so a full 900-second run of `skiplanner-api` was not tried.
- Language servers still answer slowly: about 5 definitions a second, of 14,207. While they look up the use sites of changed files, the count on the screen stands still, for up to 3 minutes in this trial.
- Not tried: SCIP and language servers on a real analyzer worker (tests with stand-ins only), and the screen in a browser.

## Phase 4 Trial

In a browser on 2026-12-29, with a throwaway app on the measured desktop and a PHP project of 1,221 chunks:

- With `EMBEDDING_PROVIDER=none` the revision was usable in about 10 seconds, and the screen said that code is found by keywords.
- A chat question searched the revision by keywords and reported no failure. The desktop has no chat model, so no answer was generated.
- After Ollama was chosen in Settings, **Add embeddings** queued the stage. It started after the references were complete, and was stopped at the end of the trial.
- Found in the trial and corrected: the button was hidden while references ran.
- Not tried: a real installation with the answer `none`, an old revision without keywords through **Re-index**, and an answer from the external model without an embedding model.

## Phase 2 Trial

On the measured desktop (i7-11700, `bge-m3` in Ollama), 2026-12-29, with throwaway stores:

- The API's own worker, with real Neo4j and Qdrant and a source of 94 chunks: usable after 2.0 seconds, all embeddings after 34 seconds. The assessment precheck returned `index_improving` before and `ready` after.
- A new commit during the embeddings stage: the stage paused 1.0 second later. Two revisions with 150 and 151 chunks needed 151 embeddings in total.
- 13,383 generated chunks: stored in 13.2 seconds without embeddings. Writing all embeddings back took 11.8 seconds, without the model's own time.
- Not tried: a full index of `skiplanner-api`. Its language servers still run before `ready` until Phase 3, so its first index is expected to stay about 15 minutes from usable.

## Waiting on

- Review of the decision and both specs. (owner: user)
- An answer to the open question in @.archcore/knowledge-base/staged-indexing.spec.md, whether an assessment may start before the stages finish. Phase 2 is built with the answer no. (owner: user)
- About 30 hand-written questions about `skiplanner-api` with the expected file for each, including some that avoid the code's own words and some in any other language the team uses. (owner: user)

## Acceptance Criteria

- After Phase 1, `retrieval_eval.py` on `skiplanner-api` puts keywords alone at 65% or more in the top 10, and combined search no lower than `bge-m3` alone. IF keywords score lower, THEN work stops before Phase 2 and the decision is reviewed.
- After Phase 2, a small re-index of a project that already has embeddings makes no more embedding calls than it does today.
- After Phase 3, a first index of `skiplanner-api` on the measured desktop (i7-11700, no GPU) is usable in under 3 minutes [expected: 1 to 2].
- A finished revision has the same chunks, call links and release-check result as one indexed before this plan.
- python_api stays under its 1,536 MB limit while a core stage follows a paused references stage.
- After Phase 5, a report compares the small model with `bge-m3` on the same questions, for speed and top-10 rate, and the user decides whether DIA offers it.
- The API and web test suites show no new failures after each phase.

## Dependencies

- Qdrant 1.18 or later, which can add a named vector to an existing collection. @api/docker-compose.yml pins v1.18.2; the HTTP call was checked on it on 2026-12-28. The installed qdrant-client 1.18.0 offers it as `create_vector_name`.
- @.archcore/knowledge-base/sync-creates-new-revisions-and-reuses-unchanged-vectors.adr.md: revisions stay immutable; background stages add to a revision's index and never change its source or chunks.
- @.archcore/installation/local-mode-fits-an-8-gb-machine-with-hosted-models.adr.md: the memory limit that rules out a second worker.
- Checked on 2026-12-29: about 60 places in 41 files accept a revision at `ready`. Those that read source, the graph or contracts get the same data as before Phase 2. Embeddings are used by `hybrid_retrieve` (chat, search, data checks), by assessment, which waits for the stage, and by rule suggestions (@api/Python-Service/app/code_quality/rule_code.py), which find fewer links until the stage finishes. Phase 3 repeats the check for references.
- Hazard: the upload path (@api/Python-Service/app/index/indexing_service.py) and the Git path (@api/Python-Service/app/telemetry/source.py) index separately, and so does the older pipeline (@api/Python-Service/app/pipelines/orchestrator.py) → all store chunks through `CodePropertyGraph.ingest` and queue the stage through `finish_job`.
- Hazard: an embeddings stage can run for hours and would hold the revision lock, which blocks removal → the stage does not take that lock. It holds the worker lock for at most about 30 seconds, and stops at the next request when its revision is no longer `ready`.
- Hazard: Cohere searches a published embedding generation, not the revision's own collection → `embedding_rebuild.py` writes keyword vectors too.
- Hazard: on a CPU-only machine a question waits behind the embedding request that is running → the search returns keyword results when the query embedding takes too long.

## Declared Delta

- create adr revisions-become-usable-before-language-servers-and-embeddings
- create spec staged-indexing
- create spec code-search-with-keywords-and-embeddings
- amend spec assessment-index-precheck — status `index_improving` while a stage is unfinished (Phase 2)
- amend spec revision-removal — removal stops a running background stage (Phase 2)
- amend spec external-static-analyzer-integrations — language servers and SCIP run after `ready`, can pause, and count `run_timeout` across runs (Phase 3)
- amend spec change-impact-analysis — coverage reasons `references_pending`, `references_failed` and `references_stopped` (Phase 3)
- amend spec dependency-and-boundary-diff — no module comparison while references of either revision are missing (Phase 3)
- amend spec resumable-local-installer — the installer asks for the embedding model and accepts `none` (Phase 4)
- amend specs code-search-with-keywords-and-embeddings, staged-indexing and resumable-local-installer — the provider `builtIn` (Phase 6)
- create guide in the published user guide — index a project without a GPU or a cloud model (Phase 4)
