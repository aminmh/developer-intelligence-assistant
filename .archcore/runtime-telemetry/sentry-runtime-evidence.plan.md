---
title: "Import Sentry Errors and Traces as Runtime Evidence"
status: draft
tags:
  - "api"
  - "runtime-telemetry"
---

## Goal

Implement @.archcore/runtime-telemetry/sentry-runtime-evidence.spec.md: projects that use Sentry get their errors (C1) and request traces (C2) linked to their code, without running this app's collector.

Baseline (2026-11-28):
- No Sentry integration exists.
- Patterns to reuse: per-project connection with a credential id (`OutlineConnectionStore`, @api/Python-Service/app/code_quality/outline.py), no-redirect HTTP opener (same file), public-host check (`assert_public_host`, @api/Python-Service/app/telemetry/git_source.py), exception vectors (`_store_exception_vectors`, @api/Python-Service/app/telemetry/aggregation.py), Symbol runtime properties (`upsert_runtime_facts`, @api/Python-Service/app/inspection/graph.py), runs (@.archcore/runs/analysis-run-store.spec.md).
- Sentry API checked against docs.sentry.io on 2026-11-28: organization issues endpoint (the per-project one is deprecated), `issues/{id}/events/latest/` with `entries[type=exception].data.values[].stacktrace.frames[]`, `release.lastCommit.id` as the SHA, Link-header paging with `results="true"`, `X-Sentry-Rate-Limit-*` headers, events table with `dataset=spans` (no `transactions`/`discover` in its dataset list), trace endpoint `organizations/{org}/trace/{trace_id}/`.

## Tasks

### Phase 1: Errors (C1), Python service

1. [x] T1 Store Sentry connections and call Sentry safely
   - files: @api/Python-Service/app/telemetry/sentry/connection.py @api/Python-Service/app/telemetry/sentry/client.py @api/Python-Service/app/tests/test_sentry_import.py
   - covers: sentry-runtime-evidence#1-4, sentry-runtime-evidence#F1
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_import.py -k "connection or client"` passes
   - proof: `pytest tests/test_sentry_import.py -k "connection or client"` @ a5f07cd

2. [x] T2 Summarize issues and events without payloads
   - files: @api/Python-Service/app/telemetry/sentry/errors.py @api/Python-Service/app/tests/test_sentry_import.py
   - covers: sentry-runtime-evidence#5-9
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_import.py -k summary` passes
   - proof: `pytest tests/test_sentry_import.py -k summary` @ a5f07cd

3. [x] T3 Resolve releases to revisions and frames to symbols
   - files: @api/Python-Service/app/telemetry/sentry/resolve.py @api/Python-Service/app/tests/test_sentry_import.py
   - covers: sentry-runtime-evidence#10-14
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_import.py -k resolve` passes
   - proof: `pytest tests/test_sentry_import.py -k resolve` @ a5f07cd

4. [x] T4 Store issues, exception vectors and symbol properties; sync as a run
   - files: @api/Python-Service/app/telemetry/sentry/store.py @api/Python-Service/app/telemetry/sentry/sync.py @api/Python-Service/app/telemetry/sentry/http.py @api/Python-Service/app/runs/model.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_sentry_import.py
   - covers: sentry-runtime-evidence#15-19, sentry-runtime-evidence#F2-F3
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_import.py -k "store or sync"` passes
   - proof: `pytest tests/test_sentry_import.py -k "store or sync"` @ a5f07cd

### Phase 2: Web connection and schedule

5. [x] T5 Keep Sentry tokens in the OS credential store through the desktop helper
   - files: @api/telemetry-dev/runtime_ssh_credentials.py @api/telemetry-dev/runtime_setup.py @api/telemetry-dev/test_runtime_ssh_credentials.py
   - covers: sentry-runtime-evidence#1
   - detail: `/code-quality-sentry` (save, status, delete) and `/code-quality-sentry-use` (read), signed for operations `code-quality-sentry-manage` / `code-quality-sentry-fetch`, service `com.devassistant.code-quality.sentry`, as for Outline.
   - done when: `cd telemetry-dev && python3 -m unittest test_runtime_ssh_credentials -k sentry` passes (the host has no pytest; the file is unittest)
   - proof: `python3 -m unittest test_runtime_ssh_credentials -k sentry` @ 5c517c7

6. [x] T6 Proxy connection, sync, issues and runs through the web server
   - files: @web/src/server/sentryRoutes.ts @web/server.ts @web/tests/sentryRoutes.test.ts @api/Python-Service/app/telemetry/sentry/http.py
   - covers: sentry-runtime-evidence#1, sentry-runtime-evidence#18
   - detail: project read access for reads, operate access for saving and syncing; the token goes from the helper to `X-Sentry-Token` and never into a response; a changed Sentry URL needs a new token.
   - done when: `cd web && npx tsx --test tests/sentryRoutes.test.ts` passes
   - proof: `npx tsx --test tests/sentryRoutes.test.ts` @ 2c658d7

7. [x] T7 Sync every connected project every 10 minutes
   - files: @web/src/server/sentryRoutes.ts @api/Python-Service/app/telemetry/sentry/http.py @web/tests/sentryRoutes.test.ts @api/Python-Service/app/tests/test_sentry_import.py
   - covers: sentry-runtime-evidence#18
   - detail: `GET /telemetry/sentry/connections` lists project and credential ids; a stopped helper or busy sync skips that project for the round.
   - done when: `cd web && npx tsx --test tests/sentryRoutes.test.ts` passes
   - proof: `npx tsx --test tests/sentryRoutes.test.ts` @ 2c658d7 (its Python endpoint and test: `pytest tests/test_sentry_import.py -k schedule` @ 5c517c7)

8. [ ] T8 Sentry panel in the Runtime view: connection, sync status, issues
   - files: @web/src/components/runtime/SentryPanel.vue @web/src/components/RuntimeView.vue
   - covers: sentry-runtime-evidence#1, sentry-runtime-evidence#18
   - detail: shown for the selected project even without collector data; issues list type, normalized message, the symbol it was thrown at, count, last seen and a link to Sentry.
   - done when: `cd web && npx vue-tsc --noEmit` passes and the panel saves a connection and lists issues in the browser

### Phase 3: Performance traces (C2)

9. [x] T9 List server transactions and read their traces from Sentry
   - files: @api/Python-Service/app/telemetry/sentry/client.py @api/Python-Service/app/tests/test_sentry_traces.py
   - covers: sentry-runtime-evidence#20-21
   - detail: events table `dataset=spans` filtered to server transactions, fields `trace`, `transaction`, `timestamp`, `release`; trace endpoint with `additional_attributes` for `code.*`, route, method, status and `db.system`. Field names beyond the docs' confirmed list are checked on the first live run.
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_traces.py -k client` passes
   - proof: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_traces.py -k client` (3 passed) @ efec9c5

10. [x] T10 Turn a trace into span rows without payloads, linked to routes, handlers, methods and tables
    - files: @api/Python-Service/app/telemetry/sentry/spans.py @api/Python-Service/app/tests/test_sentry_traces.py
    - covers: sentry-runtime-evidence#22-26
    - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_traces.py -k "rows or sql or handler"` passes
    - proof: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_traces.py -k "rows or sql or handler"` (4 passed) @ efec9c5

11. [x] T11 Write spans after errors in each sync, keep collector hours first, advance the trace cursor
    - files: @api/Python-Service/app/telemetry/sentry/sync.py @api/Python-Service/app/telemetry/sentry/store.py @api/Python-Service/app/telemetry/sentry/connection.py @api/Python-Service/app/tests/test_sentry_traces.py
    - covers: sentry-runtime-evidence#26-28, sentry-runtime-evidence#F4
    - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_traces.py -k "write or sync"` passes
    - proof: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_traces.py -k "write or sync"` (7 passed) @ efec9c5

### Phase 4: Consumers

12. [x] T12 Recent Sentry errors per symbol, in business-rule health
    - files: @api/Python-Service/app/telemetry/sentry/store.py @api/Python-Service/app/code_quality/rule_assist.py @api/Python-Service/app/code_quality/http.py @web/src/components/code-quality/ruleKnowledge.ts @web/src/components/code-quality/RuleKnowledgePanel.vue @api/Python-Service/app/tests/test_sentry_consumers.py
    - covers: sentry-runtime-evidence#30, sentry-runtime-evidence#33
    - detail: `errors_by_symbol` reads issues last seen in 14 days per canonical symbol; each rule gets `errors_reported` (symbols, issues, events, last seen), shown as an "N errors reported" badge.
    - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_consumers.py -k "errors_by_symbol or rule_health"` passes
    - proof: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_consumers.py -k "errors_by_symbol or rule_health"` (3 passed; web a236159) @ 2b567c9

13. [x] T13 Change impact flags symbols with recent Sentry errors
    - files: @api/Python-Service/app/inspection/impact_service.py @api/Python-Service/app/tests/test_sentry_consumers.py @api/Python-Service/app/tests/test_impact_route.py
    - covers: sentry-runtime-evidence#31, sentry-runtime-evidence#33
    - detail: changed and impacted rows get `sentry_errors`; the report gets `sentry: {available, window_days, symbols_with_errors}`. The agent tool and the regression check read the same report.
    - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_consumers.py -k impact` passes
    - proof: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_consumers.py -k impact` (2 passed; web a236159) @ 2b567c9

14. [x] T14 Runtime summary reports span sources
    - files: @api/Python-Service/app/telemetry/sentry/spans.py @api/Python-Service/app/telemetry/runtime.py @web/src/types.ts @web/src/components/RuntimeView.vue @api/Python-Service/app/tests/test_sentry_consumers.py
    - covers: sentry-runtime-evidence#32, sentry-runtime-evidence#33
    - detail: `span_sources` counts eligible raw spans by `indexer.source`; Runtime shows a hint when any came from Sentry.
    - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_consumers.py -k span_sources` passes and `cd web && npx vue-tsc --noEmit -p tsconfig.json` reports no errors in the changed web files
    - proof: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_sentry_consumers.py -k span_sources` (1 passed; vue-tsc: no errors in the changed web files; web a236159) @ 2b567c9

## Clarifications

- 2026-11-28: Phase 4 T12–T14 committed in api `2b567c9` and web `a236159`, proven on an export of exactly the committed files. Full Python suite: 16 failed + 1 error, none new. The running `python_api` predates Phase 4, so the labels were not checked in the browser.
- 2026-11-28: Phase 3 T9–T11 committed in api `efec9c5` (web `bbc360a` adds the sample-rate field) and proven there. `tests/test_sentry_traces.py` has 14 tests, all passing; the Phase 1 tests now switch the trace step off. Full Python suite: 16 failed + 1 error, none new. `vue-tsc` still reports only the 25 errors that exist at HEAD.
- 2026-11-28: checked against the local ClickHouse: two made-up spans for project `zz-sentry-check` were written, read back through the Runtime scope filter with their symbol, route, tables and sample ratio, found by the duplicate check, then deleted (none left). In the browser, the panel's sample-rate field sends a number; the running `python_api` refused it because it predates this phase's connection change and was not restarted again.
- 2026-11-28: design points from Phase 3:
  - Real collector data shows PHP database spans carry both `indexer.symbol_id` and `indexer.caller.symbol_id` (7 141 rows), and server spans carry the handler's symbol; Sentry spans follow the same convention, so the existing rollups count them the same way.
  - Spans inherit an ancestor's symbol only for database spans (clause 29); outgoing HTTP, cache and queue spans keep no inherited symbol.
  - Transactions are read oldest first; the trace cursor moves to the last transaction before the first trace that could not be read, also when a rate limit stops the sync. Traces already imported for the revision are skipped, so a retry adds no duplicates.
  - Collector data wins an hour at import time only: Sentry spans already written for an hour are not removed if the collector reports that hour later.
  - The connection gains an optional `traces_sample_rate` (0 < r ≤ 1), carried into `indexer.sampling.ratio`.
  - Unconfirmed against a live Sentry: the events-table fields `trace`, `timestamp`, `release`, the `project:` search key, and the trace endpoint's item keys (`event_id`, `start_timestamp`, `duration`, `children`, `additional_attributes`). The mapping skips items it cannot read.
- 2026-11-28: Phase 2 committed as `5c517c7` (api: helper and connections endpoint) and `2c658d7` (web: routes, schedule, panel; of `server.ts` only the import and the registration block). T5–T7 pass at those commits. T8 stays open: its check asks `vue-tsc --noEmit` to pass, but the project has 25 type errors at HEAD in other files (none in the panel or routes), and a live save and issue list need the restarted desktop helper and a real Sentry project.
- 2026-11-28 (before commit): Phase 2 T5–T8 implemented in the working trees of `api` and `web`. Checks: the helper's credential tests pass (3 new, 25 in the file; its 54 flow tests too); `tests/sentryRoutes.test.ts` has 7 passing tests; `tests/test_sentry_import.py` has 21. `vue-tsc --noEmit` reports no error in the new or changed files; its 25 errors exist at HEAD. The full web suite's 9 failures are all in the untracked `tests/runtimeSchema.test.ts` (another piece of work), which cannot resolve a module when it compiles `RuntimeSchemaLoader`.
- 2026-11-28: checked live after restarting `python_api` (with the user's permission): the Sentry panel renders on Runtime for `pizza`, which has no collector data, and at 375 px width with no horizontal scroll (a form column minimum was capped for this). Saving with a made-up token showed the helper path fails cleanly and the connection is rolled back. The running desktop helper predates T5, so it answered 404; that now reads "Restart it (just up)". Not yet seen live: a saved token, a sync, and the issue list — they need the desktop helper restarted and a real Sentry project.
- 2026-11-28: design points from Phase 2:
  - Routes live under `/api/runtime/projects/:projectId/` (`sentry`, `sentry/sync`, `sentry/issues`, `runs`) in @web/src/server/sentryRoutes.ts; reads need project access, saving and syncing need operator access.
  - A new Sentry URL always needs a new token and gets a new credential id; the old token is deleted from the OS store.
  - The schedule runs every 10 minutes (first round 45 s after start) with trigger `scheduled`; a project whose token cannot be read, or whose sync is still running, is skipped for that round.
- 2026-11-28: Phase 1 committed as `a5f07cd` (of `main.py`, only the two router lines); all four checks pass at that commit on its own.
- 2026-11-28 (before commit): Phase 1 T1–T4 implemented in the working tree. `tests/test_sentry_import.py` has 20 tests on recorded-style Sentry JSON, all passing. Full suite: 16 failed + 1 collection error, none new against the run before Part C (20 + 1; the four that now pass were not touched by this work). Not checked against a live Sentry.
- 2026-11-28: design points settled while building:
  - Connections, issues and the cursor live in `sentry.sqlite` at the snapshot root; sync runs in the `runs.sqlite` beside it.
  - The issue title, culprit and user count are not stored: the title often repeats the raw message.
  - An issue is attributed to its innermost resolved in-app frame (`symbol_id`); symbol properties are recomputed from every stored issue of the revision, and symbols that no longer throw lose them.
  - A name match strips a leading backslash and ignores case (PHP class names are case-insensitive); a file-and-line match needs at least two trailing path segments in common unless the frame names only a file.
  - The cursor is the newest `lastSeen` of a sync that read every page; a sync cut short by the rate limit or the 10-page cap keeps the old cursor, and re-importing is safe because every write is an upsert. A rate-limited sync finishes `succeeded` with `error_code` `sentry_rate_limited`.
  - Paging follows only `Link` URLs on the configured base URL.
  - `SENTRY_ALLOW_PRIVATE_HOSTS=1` allows a LAN-hosted Sentry over HTTP; loopback and link-local stay refused.
  - The token reaches the service only in the `X-Sentry-Token` header of `POST /telemetry/sentry/{project}/sync`; a test checks no file under the store folder contains it.

## Acceptance Criteria

- The spec's conformance cases pass on recorded Sentry JSON fixtures.
- Live: a test Sentry project receiving an exception from pizza-builder at a known commit yields a `runtime_exceptions` point with `source: "sentry"` and `sentry_error_count` on the throwing method.

## Dependencies

- @.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md — what may be stored.
- @.archcore/runs/analysis-run-store.spec.md — sync runs.
- @.archcore/knowledge-base/project-scoped-graph-identity.spec.md — revision collections.
