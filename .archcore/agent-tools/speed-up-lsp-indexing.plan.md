---
title: "Speed Up Index-Time Language Servers: Retry Last, Run in Parallel, Reuse Unchanged Files"
status: draft
tags:
  - "api"
  - "code-quality"
---

## Goal

Implement clauses 37a-37g of @.archcore/code-quality/external-static-analyzer-integrations.spec.md, per @.archcore/agent-tools/lsp-indexing-reuses-unchanged-files-and-runs-servers-in-parallel.adr.md. A re-index of a large PHP project spends its language-server time on what changed, finishes the slow high-value lookups, and reaches complete coverage over a few revisions instead of stopping at the same first 12% every time.

Baseline (2026-12-07, skiplanner `develop` d1053a3d4907, measured with the step run alone): 2,033 PHP files, 17,256 definitions; prepare 9 s; `documentSymbol` 15 s; `references` 2,019 requests in 882 s, then `run_timeout` (900 s); 12% of definitions queried; `implementation` never ran; p50 72 ms, p95 1.06 s; 24 requests hit the 15 s `request_timeout` (about 360 s). Code: one server process, one definition at a time (@api/Python-Service/app/lsp/indexer.py `_reference_loop`); no export is kept between revisions (@api/Python-Service/app/lsp/jobs.py `enrich_export`).

## Tasks

### Phase 1: Retry slow requests last and run servers in parallel

1. [x] T1 Use a short references timeout and retry timed-out definitions last with the long one

   - files: @api/Python-Service/app/lsp/indexer.py @api/Python-Service/app/config/lsps.yml @api/Python-Service/app/tests/test_lsp_indexer.py
   - covers: external-static-analyzer-integrations#37a
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_lsp_indexer.py -k retry` passes
   - note: implementation lookups keep the long timeout; clause 37a covers `references` only
   - proof: `pytest tests/test_lsp_indexer.py -k retry` @ ab09810

2. [x] T2 Run the host's configured number of language-server processes over one shared definition queue

   - files: @api/Python-Service/app/lsp/indexer.py @api/Python-Service/app/lsp/registry.py @api/Python-Service/app/config/lsps.yml @api/analyzer-worker/remote-worker.compose.yaml @api/Python-Service/app/tests/test_lsp_indexer.py
   - covers: external-static-analyzer-integrations#37b
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_lsp_indexer.py -k parallel` passes
   - proof: `pytest tests/test_lsp_indexer.py -k parallel` @ 4275a5f

3. [x] T9 Reserve part of the run for waiting retries and resume the first pass afterwards

   - files: @api/Python-Service/app/lsp/indexer.py @api/Python-Service/app/config/lsps.yml @api/Python-Service/app/tests/test_lsp_indexer.py
   - covers: external-static-analyzer-integrations#37a
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_lsp_indexer.py -k "reserve or resumes or retry_share"` passes
   - note: added after the 2026-12-07 re-measurement, in which the first pass used the whole run and `retried` was 0
   - proof: `pytest tests/test_lsp_indexer.py -k "reserve or resumes or retry_share"` @ 9798742

### Phase 2: Reuse unchanged files and grow coverage across revisions

Expanded 2026-12-07 from `feature/lsp-index-speed` at 4275a5f. Stored exports follow the repo map (@api/Python-Service/app/agent_tools/repo_map.py: one JSON per archive checksum, removed by @api/Python-Service/app/code_quality/revision_deletion.py).

3. [x] T3 Store each run's LSP export with per-definition query state, keyed by archive checksum

   - files: @api/Python-Service/app/lsp/export_store.py @api/Python-Service/app/lsp/jobs.py @api/Python-Service/app/tests/test_lsp_jobs.py
   - covers: external-static-analyzer-integrations#37c
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_lsp_jobs.py -k stored` passes
   - note: the API-process run stores and reuses; a per-project pointer names the latest export
   - proof: `pytest tests/test_lsp_jobs.py -k stored` @ adbe264

4. [x] T4 Remove a stored export with its revision when no other revision shares the archive

   - files: @api/Python-Service/app/code_quality/revision_deletion.py @api/Python-Service/app/lsp/export_store.py @api/Python-Service/app/tests/test_lsp_jobs.py
   - covers: revision-removal#7
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_lsp_jobs.py -k removed` passes
   - proof: `pytest tests/test_lsp_jobs.py -k removed` @ 4ef895d

5. [x] T5 Find the previous revision's export and the files changed or removed since it

   - files: @api/Python-Service/app/lsp/jobs.py @api/Python-Service/app/lsp/export_store.py @api/Python-Service/app/tests/test_lsp_jobs.py
   - covers: external-static-analyzer-integrations#37d
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_lsp_jobs.py -k changed_files` passes
   - proof: `pytest tests/test_lsp_jobs.py -k changed_files` @ 8c5c9bd

6. [x] T6 Query only changed and name-matched definitions, keeping references between unchanged files

   - files: @api/Python-Service/app/lsp/indexer.py @api/Python-Service/app/lsp/jobs.py @api/Python-Service/app/tests/test_lsp_indexer.py
   - covers: external-static-analyzer-integrations#37d-37e
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_lsp_indexer.py -k reuse` passes
   - proof: `pytest tests/test_lsp_indexer.py -k reuse` @ fc384bf

7. [x] T7 Spend the remaining run time on definitions no earlier run queried

   - files: @api/Python-Service/app/lsp/indexer.py @api/Python-Service/app/tests/test_lsp_indexer.py
   - covers: external-static-analyzer-integrations#37f
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_lsp_indexer.py -k backlog` passes
   - proof: `pytest tests/test_lsp_indexer.py -k backlog` @ fc384bf

8. [x] T8 Report complete coverage only when every definition is queried or reused

   - files: @api/Python-Service/app/lsp/indexer.py @api/Python-Service/app/lsp/jobs.py @api/Python-Service/app/tests/test_lsp_indexer.py
   - covers: external-static-analyzer-integrations#37g
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_lsp_indexer.py -k coverage_complete` passes
   - proof: `pytest tests/test_lsp_indexer.py -k coverage_complete` @ fc384bf

9. [x] T11 Resolve call sites in changed files with go-to-definition instead of name-matched queries

   - files: @api/Python-Service/app/lsp/indexer.py @api/Python-Service/app/lsp/client.py @api/Python-Service/app/tests/test_lsp_indexer.py
   - covers: external-static-analyzer-integrations#37e
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_lsp_indexer.py -k call_site` passes
   - proof: `pytest tests/test_lsp_indexer.py -k call_site` @ cb31237

10. [x] T10 Send the stored state to the analyzer worker and store what it returns

   - files: @api/Python-Service/app/code_quality/remote_worker.py @api/analyzer-worker/worker.py @api/Python-Service/app/lsp/jobs.py @api/Python-Service/app/tests/test_lsp_jobs.py
   - covers: external-static-analyzer-integrations#37c-37d
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_lsp_jobs.py -k worker_reuse` passes
   - proof: `pytest tests/test_lsp_jobs.py -k worker_reuse` @ 68f9b57

## Acceptance Criteria

- On skiplanner `develop`, a first run with N=1 queries at least as many definitions as today (2,019) and finishes no timed-out definition later than its retry pass allows.
- With N=3 on the analyzer worker, the same run queries about three times as many definitions in the same 900 s [expected].
- A re-index after a small change reuses the earlier export and spends most of its language-server time on the changed set; coverage grows across revisions until it reads complete.
- Reused edges match a full run on a fixture revision where every file is queried.
- Python LSP, indexing and release suites show no new failures; the measurement repeats with the same script as the baseline.

## Dependencies

- @.archcore/agent-tools/lsp-indexing-reuses-unchanged-files-and-runs-servers-in-parallel.adr.md
- @.archcore/installation/local-mode-fits-an-8-gb-machine-with-hosted-models.adr.md: N stays 1 in python_api by default.
- Hazard: several phpactor processes each build their own index → each server runs `index:build` once at start; prepare time is paid N times (9 s each, measured).
- Hazard: a reused reference goes stale when a changed file alters a symbol without naming it → the name test in clause 37e re-queries every definition whose name appears in a changed file.
- Hazard: memory with N > 1 inside python_api → the default stays 1; raising it is an operator choice with the container limit.

## Declared Delta

- create adr lsp-indexing-reuses-unchanged-files-and-runs-servers-in-parallel
- amend spec external-static-analyzer-integrations — clauses 37a-37g and the LSP speed constraint
- amend spec revision-removal — clause 7 also removes the stored LSP export
