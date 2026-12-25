---
title: "Modularize DIA"
status: draft
tags:
  - "api"
  - "frontend"
  - "installation"
  - "modules"
---

## Goal

Make DIA easier to change by giving its modules real boundaries: the core imports no module, and a module imports only the modules it declares. Then let one manifest switch routes, views and agent tools, as @.archcore/modules/optional-modules.spec.md specifies and @.archcore/modules/one-codebase-optional-modules-over-shared-core.adr.md decides.

Phases 1 and 2 are worth doing even if no module is ever switched off. The installer questions, the container planner and My commits are deferred to Phase 4. Existing installs see no change in Phases 1 to 3.

## Tasks

### Phase 1: Boundary check and the core's indexing path

1. [x] T20 Draft the manifest: put every API package under one module and declare what each requires

   - files: @api/Python-Service/app/config/modules.yml @api/Python-Service/app/tests/test_modules_registry.py
   - covers: none (package map that optional-modules#19 is checked against)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_modules_registry.py -k test_every_package_has_one_module` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_modules_registry.py -k test_every_package_has_one_module` @ 1ec372f

2. [x] T9 Add the import check with a list of today's crossings that can only shrink

   - files: @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml
   - covers: optional-modules#19
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_imports_follow_requires` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_imports_follow_requires` @ 1ec372f

3. [x] T21 Move the source-archive helpers and limits out of `code_quality/service.py` into `infra`

   - files: @api/Python-Service/app/infra/source_archive.py @api/Python-Service/app/code_quality/service.py @api/Python-Service/app/lsp/jobs.py @api/Python-Service/app/agent_tools/navigation.py @api/Python-Service/app/agent_tools/source.py @api/analyzer-worker/Dockerfile @api/analyzer-worker/worker.py @api/Python-Service/app/tests/test_worker_image_files.py @api/Python-Service/app/tests/module_crossings.yml
   - covers: none (removes one `lsp` and one `agent_tools` crossing)
   - done when: `docker compose run --rm --no-deps -v "$PWD/analyzer-worker:/analyzer-worker:ro" python-api python -m pytest tests/test_worker_image_files.py -k test_image_copies_every_imported_file` passes
   - proof: `docker compose run --rm --no-deps -v "$PWD/analyzer-worker:/analyzer-worker:ro" python-api python -m pytest tests/test_worker_image_files.py -k test_image_copies_every_imported_file` @ 1ec372f

4. [x] T22 Move the indexed-revision and symbol-hash helpers from `code_quality/rule_code.py` into `inspection`

   - files: @api/Python-Service/app/inspection/revisions.py @api/Python-Service/app/code_quality/rule_code.py @api/Python-Service/app/inspection/impact.py @api/Python-Service/app/inspection/impact_service.py @api/Python-Service/app/regression/service.py @api/Python-Service/app/regression/predictions.py @api/Python-Service/app/regression/ranking.py @api/Python-Service/app/tests/test_module_boundaries.py
   - also moves: `snapshot_definitions` and `snapshot_symbol_definitions` from @api/Python-Service/app/telemetry/runtime.py and `definition_map` from @api/Python-Service/app/telemetry/analysis.py, because `load_revision` uses them and the core may not import Runtime
   - covers: none (removes 13 crossings, among them `inspection`'s use of `rule_code` and three of `regression`'s)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_inspection_imports_no_code_quality` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_inspection_imports_no_code_quality` @ 1ec372f

5. [x] T23 Announce ready and deployed revisions through core hooks instead of calling contracts and the gate

   - files: @api/Python-Service/app/index/revision_hooks.py @api/Python-Service/app/index/indexing_service.py @api/Python-Service/app/telemetry/source.py @api/Python-Service/app/telemetry/http.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_revision_hooks.py @api/Python-Service/app/tests/test_module_boundaries.py
   - covers: none (removes five crossings: the core's imports of `release` and its ready-revision calls to `api_contracts`; the contract upload route in `telemetry/http.py` stays until Phase 2)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_revision_hooks.py -k test_ready_runs_contracts_then_gate_and_never_fails_indexing` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_revision_hooks.py -k test_ready_runs_contracts_then_gate_and_never_fails_indexing` @ cfa5191

6. [x] T24 Move the analyzer-worker client and its target settings from `code_quality` into a core package

   - files: @api/Python-Service/app/analyzer_worker/ @api/Python-Service/app/code_quality/external_analyzers.py @api/Python-Service/app/code_quality/remote_worker.py @api/Python-Service/app/index/indexing_service.py @api/Python-Service/app/lsp/jobs.py @api/analyzer-worker/Dockerfile @api/Python-Service/app/tests/test_module_boundaries.py
   - split: the connection, the settings store and the SCIP and language-server jobs move to the core; the SonarQube, Psalm, ts-facts and history-scan jobs stay in `code_quality/remote_worker.py`, because indexing does not use them
   - covers: none (removes the remaining `lsp` crossings and the indexing service's last ones)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_indexing_service_and_lsp_import_no_module` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_indexing_service_and_lsp_import_no_module` @ cfa5191

### Phase 2: Regression and the remaining crossings

Covers: optional-modules#19 with an empty crossings list (see Boundary map); expand when Phase 1 is proven.

### Phase 3: Manifest drives routes, views and agent tools

Covers: optional-modules#1-10, optional-modules#13, optional-modules#16, optional-modules#18, optional-modules#F1-F5; expand when Phase 2 is proven.

### Phase 4: Deferred: planner, installer and My commits

Covers: optional-modules#11-12, optional-modules#14-15, optional-modules#17, optional-modules#20-25, optional-modules#F6; expand when Phase 3 is proven.

## Waiting on

- Whether "hard to maintain" means running DIA or changing its code (owner: Platform team).
- A request for a module choice at install, a selection planner or My commits, before Phase 4 is expanded (owner: Platform team or user).

## Boundary map

Measured by the import check on `release.1.10.0` at `34f18d6`: 207 crossings in 102 files, 79 of them from the core. A crossing is one file importing one file it may not. @api/Python-Service/app/tests/module_crossings.yml lists them all, and each task removes its own lines from it. The check reads imports inside functions and `"module:function"` strings too.

The largest groups: core to `code-quality` 21, `regression` to `code-quality` 19, core to `frontend` 17, core to `runtime` 15. The table names the ones the tasks and Phase 2 start from.

| From | Into | What is used | Phase |
|---|---|---|---|
| `lsp`, `index` | `code_quality` | archive helpers, worker client, worker settings | 1 |
| `inspection` | `code_quality` | `load_revision`, `changed_symbols`, `symbol_hashes` | 1 |
| `index`, `telemetry` | `release`, `api_contracts` | ready and deployed revision calls | 1 |
| `index/storage.py`, `telemetry/git_source.py` | `code_quality` | Git history keys and packing | 2 |
| `index`, `infra`, `pipelines`, `telemetry/http.py` | `rag` | query normalizer, reranker, documentation retrieval, revision source | 2 |
| `inspection/impact_service.py` | `telemetry/sentry` | Sentry issues on changed symbols | 2 |
| `telemetry/http.py`, `data_admin` | Runtime files of `telemetry` | Runtime routes and stored-data inventory in core files | 2 |
| twelve files, in seven modules and the core | `telemetry/analysis.py` | shared model-call helpers that live in a Runtime file | 2 |
| `runs/store.py` | `regression`, `code_quality` | recovery handlers named in strings | 2 |
| `telemetry` (retention, source) | `code_quality`, `handoff` | revision deletion, reports, handoff holds | 2 |
| `telemetry/http.py` | `api_contracts` | contract routes | 2 |
| `telemetry/sentry` | `checkins` | check-ins derived from Sentry issues | 2 |
| `agent` plugins | `code_quality`, `testguard` | taint and evidence helpers, assertion strengths | 2 |
| `projects/frontend` | `code_quality`, `api_contracts` | frontend checks and reports, live setup | 2 |
| `regression` | `code_quality` | framework evidence, replay target checks and store, Semgrep runs, custom rules, reports, route authorization | 2 |

`regression` is the module most tied to another. Until Phase 2 is proven, `release-gate` cannot run without Assessment's code, whatever the manifest says.

Hazards for whoever moves the code:

- **Worker image.** @api/analyzer-worker/Dockerfile copies app files one by one. A moved helper that is not copied breaks the worker while every API test passes; T21 adds the check and T24 relies on it.
- **Stored data.** Worker settings and reports live in `code_quality.sqlite`. Moving code must not move or rename that file.
- **Indexing never fails because of a hook.** Contracts run before gate checks today, and neither can fail indexing. T23 keeps both properties on all three indexing paths: queued Git jobs, browser uploads, and a new vector generation.
- **Framework evidence registers Assessment checks at import.** Phase 2 must turn that into registration by the module before `regression` can use the collector alone.

## Acceptance Criteria

- Phase 1: `index` calls no feature module when a revision becomes ready, `lsp` imports none, and `inspection` no longer imports `code_quality`.
- Phase 2: the crossings list is empty, and the import check fails on any new undeclared import.
- Phase 3: with `DIA_MODULES=release-gate`, a chat request answers `module_disabled` and the CI gate step returns an outcome.
- With `DIA_MODULES` unset, routes, views and agent tools match today's install.
- The existing API test suite passes after each task, with no change to paths, response shapes or stored data.

## Dependencies

- @.archcore/modules/one-codebase-optional-modules-over-shared-core.adr.md: still `proposed`; Phases 1 and 2 hold under any outcome that keeps one codebase.
- @docs/architecture.md: the import rules this plan makes testable. It also requires vectors before a revision is `ready`, so the core keeps Qdrant.
- @.archcore/code-quality/remote-analyzer-worker.spec.md: the worker behavior T21 and T24 must preserve.
- @.archcore/release/release-gate-automation.spec.md: the automatic gate checks T23 must preserve.

## Declared Delta

- `amend` — @.archcore/modules/optional-modules.spec.md: the catalog gains the packages it omits (check-ins, handoff, test guard, bootstrap, data management, live scanner), and the Qdrant question closes as "the core keeps it".
- `amend` — @.archcore/modules/one-codebase-optional-modules-over-shared-core.adr.md: enforced boundaries, not a smaller footprint, become the answer to "hard to maintain".
- `amend` — @docs/architecture.md: the dependency rules name the core, the modules and the import check.
- `preserve` — Paths, response shapes, stored data, and worker and gate behavior during Phases 1 and 2.

## Clarifications

- 2026-12-13: Platform team feedback ("hard to maintain, split it into separate tools") started this plan; the ADR records why it stays one codebase.
- 2026-12-14: features split by audience (developer, team, both).
- 2026-12-25: the user put boundaries first and deferred the installer questions, the planner and My commits. The Makefiles show `just up-lite` already starts the six containers the release-gate-only deployment targeted, so switching modules off saves no further containers there.
- 2026-12-25: the drafted package map (T20) puts data management in the core, because several modules use its store paths; Sentry in `check-ins`, because its issues become check-ins and it needs no Runtime container; and the test bootstrapper with the agent-test checks, because they import each other. The user confirmed these three on 2026-12-25, after seeing the crossings each alternative would cause, and then the full map of 13 modules, with `data-checks` separate from `schema`.
- 2026-12-25: tasks T1 to T8 and T10 to T19 of the earlier version were removed unproven; their identifiers are not reused. T9 is the same import check, moved first.
