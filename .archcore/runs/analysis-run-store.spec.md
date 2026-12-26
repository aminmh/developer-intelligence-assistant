---
title: "Analysis Run Store"
status: draft
tags:
  - "api"
---

## Purpose & Scope

Normative for the shared store of background analysis runs in the Python service: claiming, limits, progress, cancellation, finishing, restart recovery and listing. Decision: @.archcore/runs/analysis-runs-share-one-store.adr.md.

Covered in round one: regression checks and replays, benchmarks, data-admin deletions.

Not covered: index jobs (`index_jobs` in @api/Python-Service/app/telemetry/registry.py), embedding rebuilds, orchestration jobs, and what each feature stores as its result.

## Surface

- Store: @api/Python-Service/app/runs/store.py (`RunStore`, `RunBusy`), model: @api/Python-Service/app/runs/model.py.
- Listing: `GET /runs` (@api/Python-Service/app/runs/http.py), proxied by the web server.
- Recovery: called once from the `lifespan` of @api/Python-Service/app/main.py. Each feature registers its handler (`register_recovery`) in its entry file (@api/Python-Service/app/regression/module.py, @api/Python-Service/app/code_quality/module.py), also while its module is off.
- Migrated features: @api/Python-Service/app/regression/, @api/Python-Service/app/code_quality/performance.py, @api/Python-Service/app/data_admin/.

## Normative Behavior

1. WHEN a feature claims a run, the run store MUST insert the run and check every concurrency limit in one immediate transaction.
2. IF a claim would exceed a concurrency limit, THEN the run store MUST raise `RunBusy` naming one active run that holds the limit.
3. WHEN a claim asks for a slot, the run store MUST assign the first pool value no active run of the same type holds.
4. IF every pool value is held, THEN the run store MUST raise `RunBusy`.
5. WHEN a run is claimed, the run store MUST give it status `running` and the feature's own id.
6. WHEN a feature reports progress, the run store MUST update `stage`, `percent` and `detail` of a running run only.
7. WHEN a run finishes, the run store MUST record status `succeeded`, `failed` or `cancelled` and `finished_at`.
8. WHEN a run already finished, the run store MUST ignore a later finish for it.
9. WHEN cancellation is requested, the run store MUST set `cancel_requested` on a running run.
10. WHEN the API starts, the service MUST mark every `queued` or `running` run `failed` with `error_code = interrupted`.
11. WHEN startup recovery runs, the run store MUST call each registered handler once with its interrupted runs.
12. WHEN its handler is called at startup, a feature MUST fail every row of its own that still reads running.
13. WHEN `GET /runs` is called, the API MUST return the project's runs filtered by type and status, newest first.
14. WHEN a migrated feature answers over HTTP, the feature MUST keep its response shape and its own status words.

## Constraints & Invariants

- Status is one of `queued`, `running`, `succeeded`, `failed`, `cancelled`.
- A run's `concurrency_keys` are fixed at claim time.
- Clause 12 is safe because nothing runs before startup recovery; it also fails rows written before the run store existed.
- The run row is authoritative for whether work is active; the feature's own row is authoritative for results.
- `GET /runs` needs the internal secret; the web proxy checks project read access.

## Failure Behavior

- F1. IF a feature's recovery handler raises, THEN the run store MUST log it and continue with the other runs.
- F2. IF the store is unavailable at startup, THEN the API MUST start and log the failure.

## Conformance

- A second regression check for a project that has one running gets 409, even when both requests arrive together.
- After an API restart during a benchmark, its run and its benchmark job both read failed, without anyone opening the Performance view.
- A cancel request for a benchmark is visible from another process.
