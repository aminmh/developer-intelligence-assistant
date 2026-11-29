---
title: "Implement the Shared Analysis Run Store"
status: draft
tags:
  - "api"
---

## Goal

Implement @.archcore/runs/analysis-run-store.spec.md: one run store with claims, limits, progress, cancel and startup recovery, then move regression checks and replays, benchmarks and data-admin deletions onto it.

Baseline (2026-11-28):
- Regression: `RegressionStore.claim_run` (one replay per project, `BEGIN IMMEDIATE`), `start_static` (one check per project, checked outside a transaction), `fail_interrupted` called lazily from `regression/http.py`.
- Benchmarks: `PerformanceStore.claim_run` (1 per user, 2 in total, k6 port from `K6_API_PORTS`), `_CANCELLED` in-process set, `recover_interrupted` called from `main.py` startup.
- Deletions: `Journal.create_job` behind a process lock (one at a time), `fail_interrupted` called lazily from `data_admin/http.py`.

## Tasks

### Phase 1: Store and two migrations

1. [x] T1 Add the run store: claim with limits and slots, progress, finish, cancel, recovery with handlers
   - files: @api/Python-Service/app/runs/store.py @api/Python-Service/app/runs/model.py @api/Python-Service/app/tests/test_run_store.py
   - covers: analysis-run-store#1-11, analysis-run-store#F1
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_run_store.py -k test_store_` passes
   - proof: `pytest tests/test_run_store.py -k test_store_` @ da534ac

2. [ ] T2 Recover once at startup and list runs over HTTP
   - files: @api/Python-Service/app/main.py @api/Python-Service/app/runs/http.py @api/Python-Service/app/tests/test_run_store.py
   - covers: analysis-run-store#10, analysis-run-store#13, analysis-run-store#F2
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_run_store.py -k "startup or http"` passes

3. [x] T3 Move regression checks and replays onto the store
   - files: @api/Python-Service/app/regression/service.py @api/Python-Service/app/regression/replay.py @api/Python-Service/app/regression/store.py @api/Python-Service/app/regression/http.py @api/Python-Service/app/tests/test_run_store.py
   - covers: analysis-run-store#1-2, analysis-run-store#12, analysis-run-store#14
   - detail: checks claim `regression_check` with key `regression:check:<project>` limit 1; replays claim `regression_replay` with key `regression:replay:<project>` limit 1; the lazy `fail_interrupted` becomes the registered startup handler.
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_run_store.py tests/test_regression_check.py tests/test_regression_replay.py tests/test_regression_probes.py tests/test_regression_characterize.py -k regression` passes
   - proof: `pytest tests/test_run_store.py tests/test_regression_*.py -k regression` @ da534ac

4. [x] T4 Move benchmarks onto the store
   - files: @api/Python-Service/app/code_quality/performance.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_run_store.py
   - covers: analysis-run-store#1-4, analysis-run-store#9, analysis-run-store#12, analysis-run-store#14
   - detail: keys `performance:user:<user_key>` limit 1 and `performance` limit 2; the k6 port is the run slot; `_CANCELLED` becomes `cancel_requested`.
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_run_store.py tests/test_code_quality_performance.py -k "benchmark or performance"` passes
   - proof: `pytest tests/test_run_store.py tests/test_code_quality_performance.py -k "benchmark or performance"` @ da534ac

### Phase 2: Data-admin deletions and the web proxy

- Deletions claim `data_deletion` with key `data_admin` limit 1; the start lock and lazy `fail_interrupted` go. Waits until `data_admin/` is committed (user decision, 2026-11-28).
- Web proxy for `GET /runs` with a project read check.

## Clarifications

- 2026-11-28: Phase 1 committed as `da534ac` (only this plan's lines of `main.py` and `performance.py`; the other work's bug reporting, data-admin routes and trace breakdown stayed out). T1, T3 and T4 pass at that commit. T1's check was `-k store`, which also matched the module name and so T2's tests; it now selects the store tests only. T2 stays open: its tests import `main`, which fails on a clean checkout because `analysis/schema_drafts.py` imports the untracked `analysis/schema_runtime.py` (see @.archcore/knowledge-base/project-scoped-graph-identity.plan.md); record its proof when that file is committed.
- 2026-11-28 (before commit): Phase 1 T1–T4 implemented in the working tree. `tests/test_run_store.py` has 17 tests, all passing, including two that start 6–8 claims at once. The regression and performance suites pass unchanged. Full suite: 20 failed + 1 collection error, none new against the run before Part B.
- 2026-11-28: design points settled while building:
  - Each feature store keeps its runs in a `runs.sqlite` next to its own database. In production `regression.sqlite`, `code_quality.sqlite` and `runs.sqlite` share the snapshot root, so there is one run table; tests get one per temporary folder.
  - Startup recovery calls each registered handler once with that feature's interrupted runs, and the feature fails all its own rows still marked running (spec clauses 11–12). This also fails rows left running by the version before the run store.
  - A regression check claims its run before its row exists (the check id is generated first); saving a check as `done` or `failed` finishes its run. `start_static` now validates the revision pair before reporting "busy".
  - Benchmark cancellation is `cancel_requested` on the run; a cancelled benchmark's job still reads `completed` (with its partial report), and its run reads `cancelled`.
  - `PerformanceStore().recover_interrupted()` moved from `main.py` into the performance startup handler.

## Acceptance Criteria

- Two concurrent regression-check requests for one project: one starts, one gets 409.
- An API restart during a benchmark leaves its run and its job failed before anyone opens the Performance view.
- The regression, performance and data-admin suites pass unchanged at the HTTP level.

## Dependencies

- @.archcore/runs/analysis-runs-share-one-store.adr.md — the decision.
- @.archcore/code-quality/benchmarks-run-in-background-one-at-a-time.adr.md — benchmark limits kept as they are.
- Hazard: `code_quality/performance.py` holds other uncommitted work (trace breakdown), and `data_admin/` is untracked → commit only this plan's hunks; Phase 2's deletion migration waits until `data_admin/` is committed or the user decides otherwise.
