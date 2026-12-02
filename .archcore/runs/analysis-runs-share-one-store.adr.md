---
title: "Background Analysis Runs Share One Run Store"
status: draft
tags:
  - "api"
---

## Context

Each background feature in the Python service has its own job lifecycle:
- regression checks and replays: @api/Python-Service/app/regression/store.py;
- benchmarks: @api/Python-Service/app/code_quality/performance.py `PerformanceStore`;
- data-admin deletions: @api/Python-Service/app/data_admin/journal.py.

Each one claims work, enforces a concurrency limit, records state and recovers after a restart in its own way, with its own status words (`pending/running/done/failed`, `running/completed/failed`, `running/succeeded/failed`).

Problems this causes:
- Restart recovery runs lazily, on the first request to each feature, so a feature nobody opens keeps rows that say "running" with no thread behind them.
- The regression check's one-per-project limit is checked and then created outside a transaction, so two concurrent requests can both start a check.
- Benchmark cancellation lives in an in-process set (`_CANCELLED`) that a restart forgets.
- Nothing can list "what is running for this project" across features, which Sentry sync (Part C), architecture checks (Part D) and risk reports (Part F) will need.

## Decision

1. A new `runs.sqlite` holds one `analysis_runs` row per background run. Columns:
   - identity: `id`, `project_id`, `revision_id`, `base_revision_id`;
   - kind: `analysis_type`, `trigger`;
   - lifecycle: `status` in `queued | running | succeeded | failed | cancelled`, `stage`, `percent`, `detail`, `attempts`, `error_code`, `error`;
   - bookkeeping: `owner_sub`, `concurrency_keys`, `slot`, `result_ref`, `cancel_requested`, `created_at`, `started_at`, `finished_at`.
2. The run store owns claims (with concurrency limits and an optional slot from a fixed pool), progress, cancel requests, finishing, and restart recovery.
3. A run's id is the feature's own id (check id, replay run id, benchmark run id, deletion job id). Each feature keeps its result tables and its HTTP response shapes; its old status words are kept at its own HTTP edge.
4. Restart recovery runs once, at API startup. It marks every `queued` or `running` run `failed` with `error_code = interrupted`, then calls the handler that run's feature registered for its type, so the feature marks its own row failed. Per-feature lazy scans are removed.
5. `GET /runs` lists runs by project, type and status for internal callers. The web server proxies it with a project read check.
6. Round one migrates regression checks and replays, benchmarks, and data-admin deletions. Other job mechanisms (index jobs, embedding rebuilds, orchestration jobs) move later.

## Alternatives Considered

- **Replace each feature's table with the run table.** One source for everything, but every feature's reads, history and UI change at once. Rejected for round one.
- **A generic job queue (RQ, Celery, Dramatiq).** Adds a broker and worker processes to an app that targets an 8 GB local machine (accepted ADR on local mode); the work is already in-process threads with small limits. Rejected.
- **Keep per-feature recovery, but call each one at startup.** Fixes lazy recovery but none of the other problems. Rejected.

## Consequences

- Restarted APIs never show a run as running without a thread behind it, for every migrated feature, even one nobody opens.
- Limits are enforced in one transaction for every feature.
- Benchmark cancellation survives a restart and is visible to other processes.
- A feature's status exists in two places (its own row and the run row) for round one. The run row is authoritative for "is something running"; the feature row stays authoritative for results.
- New background features (Parts C, D, E, F) claim runs through the store from the start.
