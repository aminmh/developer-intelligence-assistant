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

Phases 1 to 3 are worth doing even if no module is ever switched off. The installer questions, the container planner and My commits are deferred to Phase 6. Existing installs see no change in Phases 1 to 5.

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

### Phase 2: The core imports no module

1. [x] T25 Move JavaScript parsing, UI map extraction and assertion strengths out of features into core packages

   - files: @api/Python-Service/app/projects/frontend/parsing.py @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/projects/frontend/component_interface.py @api/Python-Service/app/projects/frontend/field_reads.py @api/Python-Service/app/projects/frontend/workspace.py (these five move to @api/Python-Service/app/projects/ui_source/) @api/Python-Service/app/testguard/strength.py (moves to @api/Python-Service/app/agent/core/assertion_strength.py) @api/Python-Service/app/agent/core/js_facts.py @api/Python-Service/app/agent/plugins/ @api/Python-Service/app/projects/js_ts_index.py @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml
   - stays: `projects/frontend/service.py`, `handlers.py`, `component_context.py` and `live_setup.py`, which are the UI map feature
   - covers: none (removes 18 crossings, 15 of them from the core)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_language_plugins_import_no_frontend_or_test_module` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_language_plugins_import_no_frontend_or_test_module` @ ce6e876

2. [x] T26 Move the evidence, search and approval helpers the core uses out of features

   - files: @api/Python-Service/app/code_quality/framework_evidence.py and @api/Python-Service/app/code_quality/testing_checks.py (`archive_context`, `collect_capabilities`, `reaches` move to @api/Python-Service/app/agent/core/evidence.py) @api/Python-Service/app/code_quality/evidence_files.py (moves to @api/Python-Service/app/inspection/evidence_files.py) @api/Python-Service/app/code_quality/exclusions.py (moves to @api/Python-Service/app/infra/exclusions.py, with the read of a project's patterns from `ReportStore`) @api/Python-Service/app/code_quality/taint_analysis.py (`analysable` moves to @api/Python-Service/app/infra/source_archive.py) @api/Python-Service/app/rag/reranker.py, @api/Python-Service/app/rag/query_normalizer.py and @api/Python-Service/app/rag/domain_dictionary.py (move to @api/Python-Service/app/index/) @api/Python-Service/app/rag/doc_retrieval.py (moves to @api/Python-Service/app/knowledge/) @api/Python-Service/app/code_quality/rule_search.py (the collection name moves to @api/Python-Service/app/data_admin/ownership.py) @api/Python-Service/app/analysis/schema_migrations.py (`UnsupportedMigration` moves to @api/Python-Service/app/agent/migration/adapters.py) @api/Python-Service/app/config/modules.yml @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml
   - rule: a store of exclusion patterns that exists but cannot be read raises; an empty list would open excluded files
   - map change: `agent_tools/approvals.py` becomes a core file, because the core's tool runtime stores approvals
   - covers: none (removes 22 crossings, 14 of them from the core)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_core_uses_no_feature_helper` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_core_uses_no_feature_helper` @ 9bac994

3. [x] T27 Split the ClickHouse connection from the Runtime reports and move it into the core

   - files: @api/Python-Service/app/telemetry/clickhouse.py (new: connection, `rows`, `execute`, table names, `SPAN_SCOPE`) @api/Python-Service/app/telemetry/span_times.py (new: `span_time_breakdown`) @api/Python-Service/app/telemetry/runtime.py @api/Python-Service/app/telemetry/runtime_storage.py @api/Python-Service/app/telemetry/span_schema.py @api/Python-Service/app/telemetry/rollups.py @api/Python-Service/app/telemetry/sentry/spans.py @api/Python-Service/app/data_admin/deletion.py @api/Python-Service/app/data_admin/inventory.py @api/Python-Service/app/code_quality/performance.py @api/Python-Service/app/code_quality/live_performance.py @api/Python-Service/app/code_quality/revision_deletion.py @api/Python-Service/app/regression/replay.py @api/Python-Service/app/api_contracts/runtime_observations.py @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml
   - stays: request lists, summaries, analysis and span-table creation, in the `runtime` module
   - covers: none (removes 13 crossings, three of them from the core)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_stored_spans_are_read_without_the_runtime_module` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_stored_spans_are_read_without_the_runtime_module` @ 8348c91

4. [x] T28 Move the Runtime and contract routes out of `telemetry/http.py` with unchanged paths

   - files: @api/Python-Service/app/telemetry/http.py @api/Python-Service/app/telemetry/runtime_http.py (new, in the `runtime` module) @api/Python-Service/app/telemetry/snapshot.py @api/Python-Service/app/rag/revision_source.py @api/Python-Service/app/routers/api_contracts.py @api/Python-Service/app/index/revision_hooks.py @api/Python-Service/app/main.py @api/Python-Service/app/config/modules.yml @api/Python-Service/app/tests/test_api_paths.py (new: every `/telemetry` method and path, recorded before the move) @api/Python-Service/app/tests/test_revision_hooks.py @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml
   - also: a deployment report tells Runtime to refresh its pages through a new `on_deployments_changed` hook. `on_deployed` runs per listed project, so it misses the report in which the last container stopped
   - stays: `/telemetry/chat/revisions` and `/telemetry/chat/scope`, because the project switcher and Knowledge Base read them too; only `revision_label` moves, from Chat into the core
   - covers: none (removes 16 crossings of the core; two of them stay as Runtime's own use of the database schema module)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_telemetry_routes_import_no_module` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_telemetry_routes_import_no_module` @ f5e0435

5. [x] T29 Move revision removal and Git history into the core; features register what they remove or keep

   - files: @api/Python-Service/app/code_quality/revision_deletion.py (moves to @api/Python-Service/app/index/revision_removal.py) @api/Python-Service/app/code_quality/history_secrets.py (the bundle and key helpers move to @api/Python-Service/app/infra/git_history.py, the Betterleaks lookup to @api/Python-Service/app/infra/secret_scanner.py; the secret scan stays) @api/Python-Service/app/code_quality/service.py @api/Python-Service/app/code_quality/http.py @api/Python-Service/app/telemetry/retention.py @api/Python-Service/app/telemetry/source.py @api/Python-Service/app/telemetry/git_source.py @api/Python-Service/app/index/storage.py @api/Python-Service/app/data_admin/deletion.py @api/Python-Service/app/bootstrap/churn.py @api/Python-Service/app/bootstrap/service.py @api/Python-Service/app/handoff/history.py @api/Python-Service/app/handoff/work_log.py @api/Python-Service/app/main.py @api/analyzer-worker/Dockerfile @api/analyzer-worker/worker.py @api/Python-Service/app/tests/test_revision_removal_hooks.py (new) @api/Python-Service/app/tests/module_crossings.yml
   - uses: `keep_revisions` in `telemetry/retention.py` for assessment reports and handoff holds, as the release gate already does
   - covers: none (removes 11 crossings, seven of them from the core)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_revision_removal_hooks.py -k test_each_feature_removes_its_data_and_a_failure_keeps_the_revision` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_revision_removal_hooks.py -k test_each_feature_removes_its_data_and_a_failure_keeps_the_revision` @ 734f5d7

6. [x] T30 Register agent tools, run recovery, Sentry errors and the feedback rebuild from `main.py`

   - files: @api/Python-Service/app/agent_tools/builtins.py @api/Python-Service/app/runs/store.py @api/Python-Service/app/inspection/impact_service.py @api/Python-Service/app/routers/embedding_jobs.py (the route-feedback rebuild moves to @api/Python-Service/app/rag/feedback_http.py, path unchanged) @api/Python-Service/app/telemetry/sentry/store.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_module_registrations.py (new) @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml @docs/architecture.md
   - order: last, because its check needs T25 to T29
   - covers: optional-modules#19 (its second half: no import from the core into a module; removes the core's last nine crossings)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_core_imports_no_module` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_core_imports_no_module` @ acd8fd6

### Phase 3: Regression and the links between modules

T31 to T38 move shared helpers, with no change to behavior. T39 then lets the manifest name the links that stay. The counts are of the 96 crossings the phase starts from.

1. [x] T31 Move the shared model-reply and source-excerpt helpers out of `telemetry/analysis.py` into the core

   - files: @api/Python-Service/app/telemetry/analysis.py @api/Python-Service/app/runtime/model_json.py (new: `_parse_model_json`, `AnalysisError`) @api/Python-Service/app/inspection/source_context.py (new: `_source_context`, `_redact_source`) @api/Python-Service/app/data_checks/draft.py @api/Python-Service/app/handoff/notes.py @api/Python-Service/app/code_quality/rule_generation.py @api/Python-Service/app/code_quality/rule_assist.py @api/Python-Service/app/api_contracts/ai_drift.py @api/Python-Service/app/checkins/improvement_plan.py @api/Python-Service/app/checkins/root_cause.py @api/Python-Service/app/checkins/plan_evidence.py @api/Python-Service/app/regression/drafted_rules.py @api/Python-Service/app/regression/equivalence.py @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml
   - covers: none (removes 10 crossings)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_model_replies_are_read_without_the_runtime_module` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_model_replies_are_read_without_the_runtime_module` @ af9f62a5

2. [x] T32 Move Semgrep runs, custom rules and the names Assessment shares into the core

   - files: @api/Python-Service/app/code_quality/analyzers.py, @api/Python-Service/app/code_quality/rules.py and @api/Python-Service/app/code_quality/rule_generation.py (move to @api/Python-Service/app/static_rules/) @api/Python-Service/app/code_quality/service.py (`inventory_archive`, `AssessmentError`, `CATEGORIES`, `MAX_FINDINGS` and `_store_path` move to the core) @api/Python-Service/app/code_quality/semantic_context.py (`_FAILURE_REASONS` moves to @api/Python-Service/app/inspection/revisions.py) @api/Python-Service/app/code_quality/business_rules.py @api/Python-Service/app/code_quality/rule_index.py @api/Python-Service/app/code_quality/rule_code.py @api/Python-Service/app/code_quality/http.py @api/Python-Service/app/agent_tools/static_rules.py @api/Python-Service/app/regression/drafted_rules.py @api/Python-Service/app/regression/static_rules_diff.py @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml
   - uses: `saved_exclusions` in `infra/exclusions.py` where `regression` reads a project's patterns from `ReportStore` today
   - stays: the assessment itself, its reports and the custom-rule routes
   - covers: none (removes 10 crossings)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_semgrep_runs_without_the_assessment_module` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_semgrep_runs_without_the_assessment_module` @ d8cd7adc

3. [x] T33 Move saved live targets, their address checks and the internal route check into the core

   - files: @api/Python-Service/app/infra/live_targets.py (new: origin, host and route checks, `request_target`, `_PinnedHTTPS`, `replay_user_key`, and the store of saved targets) @api/Python-Service/app/infra/internal_auth.py (new: `_authorize`, `_performance_project`) @api/Python-Service/app/code_quality/performance.py @api/Python-Service/app/code_quality/live.py @api/Python-Service/app/code_quality/http.py @api/Python-Service/app/regression/probes.py @api/Python-Service/app/regression/replay.py @api/Python-Service/app/regression/replay_service.py @api/Python-Service/app/regression/store.py @api/Python-Service/app/regression/http.py @api/Python-Service/app/handoff/http.py @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml
   - rule: the address checks move unchanged, because they stop a target from reaching DIA's own services
   - stays: benchmark runs, jobs and reports; targets stay in the same table of `code_quality.sqlite`
   - covers: none (removes 7 crossings)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_replay_reaches_targets_without_the_assessment_module` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_replay_reaches_targets_without_the_assessment_module` @ 4283c046

4. [x] T34 Move the front-end source checks and the uploaded tool reports into the core

   - files: @api/Python-Service/app/code_quality/frontend_checks.py and @api/Python-Service/app/code_quality/frontend_reports.py (move to @api/Python-Service/app/projects/ui_source/) @api/Python-Service/app/code_quality/service.py @api/Python-Service/app/code_quality/http.py @api/Python-Service/app/projects/frontend/service.py @api/Python-Service/app/regression/service.py @api/Python-Service/app/regression/frontend_release.py @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml
   - order: after T32, which moves `_store_path`
   - covers: none (removes 4 crossings)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_frontend_checks_run_without_the_assessment_module` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_frontend_checks_run_without_the_assessment_module` @ fe93820b

5. [x] T35 Move API path matching, contract comparison and CODEOWNERS reading into the core

   - files: @api/Python-Service/app/projects/api_paths.py (new: `path_matches`, `partners` and their helpers from @api/Python-Service/app/testguard/crossapp.py, `_path_key` from @api/Python-Service/app/telemetry/sentry/spans.py) @api/Python-Service/app/api_contracts/breaking.py (moves to @api/Python-Service/app/projects/contract_breaks.py) @api/Python-Service/app/checkins/codeowners.py (`_read_codeowners` moves to @api/Python-Service/app/inspection/codeowners.py) @api/Python-Service/app/projects/frontend/handlers.py @api/Python-Service/app/regression/ranking.py @api/Python-Service/app/regression/inferred_contract.py @api/Python-Service/app/regression/service.py @api/Python-Service/app/handoff/context.py @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml
   - covers: none (removes 5 crossings)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_api_paths_are_matched_in_the_core` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_api_paths_are_matched_in_the_core` @ 31dca54a

6. [x] T36 Move the gate's finding rules and the test-to-behavior link into `regression`

   - files: @api/Python-Service/app/regression/findings.py (new: effects, severities, `POLICY_VERSION`, `new_finding`, `findings_from_report`, `checks_for`) @api/Python-Service/app/release/gate.py @api/Python-Service/app/release/http.py @api/Python-Service/app/regression/provenance.py @api/Python-Service/app/regression/verification.py @api/Python-Service/app/regression/replay.py @api/Python-Service/app/testguard/compare.py (`link_behavior` moves to @api/Python-Service/app/regression/behavior_links.py) @api/Python-Service/app/testguard/service.py @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml
   - why there: `release-gate` and `test-checks` both require `regression` already
   - stays: `evaluate`, acceptances and baselines, in `release-gate`; `POLICY_VERSION` keeps its value
   - covers: none (removes 3 crossings)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_regression_imports_no_release_gate` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_regression_imports_no_release_gate` @ 99fcbed0

7. [x] T37 Give business rules their own router, with unchanged paths, and the Outline connection

   - files: @api/Python-Service/app/code_quality/business_rules_http.py (new: the business-rule, rule-knowledge and Outline routes) @api/Python-Service/app/code_quality/http.py @api/Python-Service/app/code_quality/outline.py @api/Python-Service/app/main.py @api/Python-Service/app/config/modules.yml @api/Python-Service/app/tests/test_api_paths.py (gains every `/code-quality` method and path, recorded before the move) @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml
   - map change: `code_quality/outline.py` and the new file belong to `business-rules`, which the spec already names as the module that uses Outline
   - shared: `read_outline_payload` goes to @api/Python-Service/app/infra/request_body.py, because starting an assessment reads the same body
   - order: after T32 and T33, whose shared names and route check it uses
   - covers: none (removes 6 crossings; 3 come back as links to Runtime, Sentry and Outline)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_assessment_routes_import_no_business_rules` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_assessment_routes_import_no_business_rules` @ 851266c5

8. [x] T38 Move request evidence into the UI map module and the span-source count into Runtime

   - files: @api/Python-Service/app/telemetry/request_evidence.py (moves to @api/Python-Service/app/projects/frontend/request_evidence.py) @api/Python-Service/app/projects/frontend/component_context.py @api/Python-Service/app/routers/frontend.py @api/Python-Service/app/telemetry/sentry/spans.py (`span_sources` moves to @api/Python-Service/app/telemetry/runtime.py) @api/Python-Service/app/config/modules.yml @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml
   - covers: none (removes 4 crossings; 1 comes back as a link to Runtime)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_runtime_imports_no_frontend_or_sentry` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_runtime_imports_no_frontend_or_sentry` @ 1e27ff10

9. [x] T39 List the exact files each module may read under `uses`, and delete the crossings list

   - files: @api/Python-Service/app/config/modules.yml @api/Python-Service/app/tests/test_modules_registry.py @api/Python-Service/app/tests/test_module_boundaries.py @api/Python-Service/app/tests/module_crossings.yml (deleted) @docs/architecture.md
   - rule: the check also fails when a `uses` file is imported outside a function, when no import needs an entry, and when an entry names no file of that module
   - order: last, because it lists what T31 to T38 leave
   - covers: optional-modules#19
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_uses_names_each_link_once_and_inside_a_function` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_uses_names_each_link_once_and_inside_a_function` @ b95ac776

### Phase 4: The API runs only the selected modules

T40 and T41 move routes with no change to behavior. T42 to T45 add the selection. `DIA_MODULES` is not offered in the Compose file or the docs before Phase 5, because until then the web app still shows every page.

1. [x] T40 Move the routes that core pages and other modules need into the core, paths unchanged

   - files: @api/Python-Service/app/routers/revisions.py (new: remove, re-index, cancel and progress of a revision) @api/Python-Service/app/routers/project_settings.py (new: saved live targets, analyzer worker settings and checks, uploaded tool reports) @api/Python-Service/app/code_quality/http.py @api/Python-Service/app/code_quality/external_analyzers.py (`capability_snapshot` moves to @api/Python-Service/app/analyzer_worker/client.py) @api/Python-Service/app/code_quality/performance.py (checking and saving a target moves to @api/Python-Service/app/infra/target_settings.py) @api/Python-Service/app/telemetry/http.py (gains the project list of `/telemetry/runtime/projects`) @api/Python-Service/app/telemetry/runtime_http.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_api_paths.py @api/Python-Service/app/tests/test_module_boundaries.py
   - why: the Knowledge base, the file list and Database schema call these; with Assessment or Runtime off they would stop working
   - rule: Runtime registers what adds trace activity to the project list; without Runtime the list has no activity
   - stays: SonarQube checks and issues, custom rules, exclusions and benchmark runs, in `code-quality`
   - covers: none (without it optional-modules#3 breaks core pages)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_routes_of_core_pages_belong_to_the_core` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_routes_of_core_pages_belong_to_the_core` @ 09ad7009

2. [x] T41 Move the chat routes out of `main.py` into the chat module, paths unchanged

   - files: @api/Python-Service/app/rag/http.py (new: `/classify`, `/extract`, `/answer`, `/feedback`, `/evaluate`, `/retrieval-insights` and the saved chats) @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_api_paths.py (gains every path of `main.py`, recorded before the move) @api/Python-Service/app/tests/test_module_boundaries.py
   - stays: the other 43 routes of `main.py`, which are the core's
   - covers: none (the API cannot leave out routes that `main.py` defines)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_main_defines_no_chat_route` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_module_boundaries.py -k test_main_defines_no_chat_route` @ ae1ede8b

3. [x] T42 Resolve `DIA_MODULES` and the bundles from the manifest, and refuse unknown names

   - files: @api/Python-Service/app/modules/registry.py (new) @api/Python-Service/app/config/modules.yml (the `modules` package, and `bundled: false` on `runtime`) @api/Python-Service/app/tests/test_modules_registry.py
   - rule: bundles are computed from `audience`, never listed a second time
   - covers: optional-modules#1-2, optional-modules#26, optional-modules#F1-F2
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_modules_registry.py -k test_resolve_and_refuse` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_modules_registry.py -k test_resolve_and_refuse` @ a703637d

4. [x] T43 Start each enabled module from its own entry file instead of `main.py`

   - files: @api/Python-Service/app/modules/startup.py (new) @api/Python-Service/app/modules/registry.py @api/Python-Service/app/main.py @api/Python-Service/app/config/modules.yml (names each entry file) @api/Python-Service/app/rag/module.py @api/Python-Service/app/projects/frontend/module.py @api/Python-Service/app/analysis/schema_module.py @api/Python-Service/app/data_checks/module.py @api/Python-Service/app/telemetry/runtime_module.py @api/Python-Service/app/checkins/module.py @api/Python-Service/app/handoff/module.py @api/Python-Service/app/regression/module.py @api/Python-Service/app/testguard/module.py @api/Python-Service/app/release/module.py @api/Python-Service/app/code_quality/module.py @api/Python-Service/app/code_quality/business_rules_module.py (all new) @api/Python-Service/app/tests/test_modules_registry.py @docs/architecture.md
   - on only: routes, agent tools, revision hooks, change-impact errors, startup work and timed work
   - always: removal with a revision, kept revisions and run recovery, also for a module that is off
   - rule: the entry file imports the module inside its functions, so a module that is off loads no route
   - order: after T40 to T42
   - covers: optional-modules#3, optional-modules#10, optional-modules#16, optional-modules#F3
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_modules_registry.py -k test_only_enabled_modules_start` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_modules_registry.py -k test_only_enabled_modules_start` @ a10d9273

5. [x] T44 Report a link into a module that is off instead of reading it

   - files: @api/Python-Service/app/modules/registry.py, and the 23 files that read another module: @api/Python-Service/app/agent_tools/testing.py @api/Python-Service/app/api_contracts/service.py @api/Python-Service/app/bootstrap/service.py @api/Python-Service/app/checkins/latency.py @api/Python-Service/app/checkins/plan_evidence.py @api/Python-Service/app/code_quality/business_rules_http.py @api/Python-Service/app/code_quality/http.py @api/Python-Service/app/code_quality/service.py @api/Python-Service/app/data_checks/draft.py @api/Python-Service/app/handoff/activity.py @api/Python-Service/app/handoff/brief.py @api/Python-Service/app/handoff/context.py @api/Python-Service/app/handoff/items.py @api/Python-Service/app/handoff/work_log.py @api/Python-Service/app/projects/frontend/request_evidence.py @api/Python-Service/app/rag/answer_service.py @api/Python-Service/app/rag/http.py (business rules in a chat answer; `main.py` hid this link until T41) @api/Python-Service/app/regression/ranking.py @api/Python-Service/app/regression/service.py @api/Python-Service/app/telemetry/runtime_http.py @api/Python-Service/app/telemetry/sentry/spans.py @api/Python-Service/app/testguard/crossapp.py @api/Python-Service/app/testguard/fixtures.py @api/Python-Service/app/tests/test_modules_registry.py
   - also: where those readers' answers are built, so the reason reaches the user: @api/Python-Service/app/checkins/http.py @api/Python-Service/app/checkins/plan_outcomes.py @api/Python-Service/app/handoff/http.py @api/Python-Service/app/handoff/notes.py @api/Python-Service/app/handoff/transfers.py @api/Python-Service/app/regression/findings.py
   - rule: the reader uses the "not available, because" answer it already has, with the module's name as the reason
   - rule: with `frontend` off, a release check reads no contract file and says so; it never reads as "no breaking change"
   - order: after T42
   - covers: optional-modules#27
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_modules_registry.py -k test_uses_of_a_disabled_module_is_reported_off` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_modules_registry.py -k test_uses_of_a_disabled_module_is_reported_off` @ 18ed1a96

6. [x] T45 Serve `GET /modules` with each module's status, reason, views and missing settings

   - files: @api/Python-Service/app/modules/registry.py @api/Python-Service/app/modules/http.py (new) @api/Python-Service/app/config/modules.yml (gains `views` and `settings`) @api/Python-Service/app/modules/startup.py @api/Python-Service/app/telemetry/runtime_module.py @api/Python-Service/app/code_quality/module.py (their own checks) @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_modules_registry.py @docs/architecture.md
   - order: after T43, whose load failures it reports
   - covers: optional-modules#6, optional-modules#13, optional-modules#F4
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_modules_registry.py -k test_status_reasons_and_degraded` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_modules_registry.py -k test_status_reasons_and_degraded` @ 0436f3c1

### Phase 5: The web app and the CI step follow the selection

Measured on `4c8fffcc`: every API path belongs to exactly one module, and the web server has 377 routes. Nearly every web route calls the API paths of one module, so a route can name its module where it is registered. No list of web addresses is kept next to the manifest.

1. [x] T46 Answer `module_disabled` for every web route of a module that is off

   - files: @web/src/server/modules.ts (new: reads and briefly keeps `GET /modules`, serves `GET /api/modules`, and wraps the routes of one module) @web/server.ts (chat, runtime and schema routes) @web/src/server/ideRoutes.ts @web/src/server/checkinIngress.ts @web/src/server/checkinRoutes.ts @web/src/server/sentryRoutes.ts @web/src/server/githubCheckins.ts @web/src/server/contractRoutes.ts @web/src/server/frontendRoutes.ts @web/src/server/handoffRoutes.ts @web/src/server/regressionRoutes.ts @web/src/server/releaseGateRoutes.ts @web/src/server/releaseStatusPublisher.ts @web/src/server/codeQualityRoutes.ts (holds core, `code-quality` and `business-rules` routes) @web/src/server/dataCheckRoutes.ts @web/src/server/schemaDraftRoutes.ts @web/src/server/runtimeSchemaRoutes.ts @web/tests/modules.test.ts (new)
   - also: `/code-tools/impact` and `/code-tools/read` move from `chat` to the core, paths unchanged, because change impact belongs to the core; the revision resolver they share with `chat` moves along (@api/Python-Service/app/index/revision_source.py): @api/Python-Service/app/config/modules.yml @api/Python-Service/app/rag/module.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_module_boundaries.py
   - rule: the check runs after sign-in or the token check, so nobody signed out learns which modules run
   - rule: the test keeps the list of core addresses; a new route that is neither on it nor names a module fails
   - rule: timed jobs skip their round while their module is off; today Handoff would log a false warning every 10 minutes
   - covers: optional-modules#4, optional-modules#32, optional-modules#F7
   - done when: `npx tsx --test --test-name-pattern="disabled module answers module_disabled for browser, IDE and CI" tests/modules.test.ts` in @web/ passes
   - proof: `npx tsx --test --test-name-pattern="disabled module answers module_disabled for browser, IDE and CI" tests/modules.test.ts` @ c031354e

2. [x] T47 Report a switched-off gate as `incomplete` in the CI step instead of a curl error

   - files: @ide/ci/release-gate/release-gate.sh @ide/ci/release-gate/test_release_gate_step.py @ide/ci/release-gate/README.md
   - gate: prints the module's name, sets `outcome=incomplete` and `reason=module_disabled`, posts the commit status and exits 1
   - baseline: prints a warning that nothing was recorded, and exits 0; every other error still fails the job
   - note: a pipeline that pins an older version of the step keeps the curl error (exit 22); the README says so
   - order: after T46, whose answer it reads
   - covers: optional-modules#5, optional-modules#28
   - done when: `python3 -m unittest ide/ci/release-gate/test_release_gate_step.py -k test_module_that_is_off` passes
   - proof: `python3 -m unittest ide/ci/release-gate/test_release_gate_step.py -k test_module_that_is_off` @ d6e6f61b

3. [x] T48 Build the sidebar, tabs and Settings sections from `GET /api/modules`

   - files: @web/src/utils/modules.ts (new: which views show, the first view, and the reason for one that is off) @web/src/composables/useModules.ts (new) @web/src/components/ModuleOff.vue (new) @web/src/App.vue @web/src/components/CodeQualityView.vue @web/src/components/KnowledgeBaseView.vue @web/src/components/RAGConfig.vue @web/tests/modulesNav.test.ts (new) @api/Python-Service/app/config/modules.yml (`chat` gains the view `config/prompt`, which it lacks today)
   - rule: a view of two modules, such as Database schema, stays while one of them runs
   - rule: a link to a view that is off opens a page with the module's name, the reason, and that whoever runs this install turns it on with `DIA_MODULES`
   - rule: a degraded module keeps its views, with its reason shown; if the list cannot be read, every view shows (optional-modules#F7)
   - order: after T46, which serves the list
   - covers: optional-modules#7-8, optional-modules#29, optional-modules#F5
   - done when: `npx tsx --test --test-name-pattern="navigation follows the modules of the API" tests/modulesNav.test.ts` in @web/ passes
   - proof: `npx tsx --test --test-name-pattern="navigation follows the modules of the API" tests/modulesNav.test.ts` @ c7d181ac

4. [x] T49 Show parts of a switched-off module as off, and hide buttons leading into it

   - files: @web/src/utils/modules.ts @web/src/App.vue (loading saved chats, and Hand off in the members panel) @web/src/components/CodeQualityView.vue, @web/src/components/regression/RegressionCheck.vue, @web/src/components/regression/RegressionDependencies.vue, @web/src/components/regression/TestsView.vue and @web/src/components/regression/TestPriorities.vue (Ask the agent, Open tests, test changes) @web/src/components/release/ReleaseGate.vue (saving a drafted rule needs `code-quality`) @web/src/components/checkins/SonarQubePanel.vue (`code-quality`) @web/src/components/UiMapView.vue and @web/src/components/LiveSetup.vue (`runtime`) @web/src/components/DatabaseSchemaView.vue (`data-checks`, `runtime`, `schema`) @web/src/components/KnowledgeBaseView.vue (contracts badge) @web/src/components/code-quality/performance/RunResult.vue (link to Runtime) @web/src/components/ModulePartOff.vue (new: the note shown in place of such a part) @web/tests/modulesNav.test.ts
   - also, found while building: @web/src/components/code-quality/RuleLinksPanel.vue and @web/src/components/RuntimeView.vue (`business-rules`), and @web/src/components/config/ExternalModelCard.vue (route feedback of `chat`)
   - rule: an enabled page makes no call to a module that is off
   - order: after T48
   - covers: optional-modules#30-31
   - done when: `npx tsx --test --test-name-pattern="parts of a module that is off say so" tests/modulesNav.test.ts` in @web/ passes
   - proof: `npx tsx --test --test-name-pattern="parts of a module that is off say so" tests/modulesNav.test.ts` @ 2bb39b0c

5. [x] T50 Offer accepting findings and recording baselines only to operators

   - files: @web/src/App.vue @web/src/components/CodeQualityView.vue @web/src/components/release/ReleaseGate.vue @web/src/utils/releaseGate.ts @web/tests/modulesNav.test.ts
   - why: today the page shows both to everyone, and the server refuses them only after the click
   - rule: the server's own check stays as it is
   - covers: optional-modules#18
   - done when: `npx tsx --test --test-name-pattern="only operators are offered gate actions" tests/modulesNav.test.ts` in @web/ passes
   - proof: `npx tsx --test --test-name-pattern="only operators are offered gate actions" tests/modulesNav.test.ts` @ 6f76609a

6. [x] T51 List every module under Settings, and offer `DIA_MODULES` in Compose and the docs

   - files: @web/src/components/config/ModulesCard.vue (new) @web/src/components/RAGConfig.vue @web/src/utils/modules.ts @web/tests/modulesNav.test.ts @api/Python-Service/app/config/modules.yml (gains `purpose`, one sentence per module) @api/Python-Service/app/modules/http.py @api/Python-Service/app/tests/test_modules_registry.py @api/docker-compose.yml (`DIA_MODULES: ${DIA_MODULES:-}`) @api/.env.example @docs/installation.md @docs/architecture.md @README.md
   - shows: audience, purpose, status, reason and missing settings of each module, read-only, for every signed-in user
   - docs: switching a module off starts no fewer containers yet, and its data is kept
   - order: last, because it makes the setting known to users
   - covers: optional-modules#9
   - done when: `npx tsx --test --test-name-pattern="Modules lists every module with its status and reason" tests/modulesNav.test.ts` in @web/ passes
   - proof: `npx tsx --test --test-name-pattern="Modules lists every module with its status and reason" tests/modulesNav.test.ts` @ 87272b30

### Phase 6: Deferred: planner, installer and My commits

Covers: optional-modules#11-12, optional-modules#14-15, optional-modules#17, optional-modules#20-25, optional-modules#F6; expand when Phase 5 is proven.

## Waiting on

- Whether "hard to maintain" means running DIA or changing its code (owner: Platform team).
- A request for a module choice at install, a selection planner or My commits, before Phase 6 is expanded (owner: Platform team or user).

## Boundary map

Measured by the import check on `release.1.10.0` at `34f18d6`: 207 crossings in 102 files, 79 of them from the core. A crossing is one file importing one file it may not. `tests/module_crossings.yml` listed them all, and each task removed its own lines from it, until T39 deleted it. The check reads imports inside functions and `"module:function"` strings too.

Phase 1 left 183 crossings in 94 files, 64 of them from the core (measured at `cae86f0`). Phase 2 removes those 64, and 25 between modules that use the same helpers. Two reappear between modules in T28, so 96 are left for Phase 3.

The table names the groups the tasks start from.

| From | Into | What is used | Phase |
|---|---|---|---|
| `lsp`, `index` | `code_quality` | archive helpers, worker client, worker settings | 1 |
| `inspection` | `code_quality` | `load_revision`, `changed_symbols`, `symbol_hashes` | 1 |
| `index`, `telemetry` | `release`, `api_contracts` | ready and deployed revision calls | 1 |
| `index/storage.py`, `telemetry/git_source.py` | `code_quality` | Git history keys and packing | 2 |
| `index`, `infra`, `pipelines`, `telemetry/http.py` | `rag` | query normalizer, reranker, documentation retrieval, revision source | 2 |
| `inspection/impact_service.py` | `telemetry/sentry` | Sentry issues on changed symbols | 2 |
| `telemetry/http.py`, `data_admin` | Runtime files of `telemetry` | Runtime routes and stored-data inventory in core files | 2 |
| ten files, in seven modules | `telemetry/analysis.py` | shared model-call helpers that live in a Runtime file | 3 |
| `runs/store.py` | `regression`, `code_quality` | recovery handlers named in strings | 2 |
| `telemetry` (retention, source) | `code_quality`, `handoff` | revision deletion, reports, handoff holds | 2 |
| `telemetry/http.py` | `api_contracts` | contract routes | 2 |
| `agent` plugins | `projects/frontend`, `code_quality`, `testguard` | JavaScript parsing, UI map, taint and evidence helpers, assertion strengths | 2 |
| `projects/frontend` | `code_quality`, `testguard` | frontend checks and reports, path matching | 3 |
| `regression` | `code_quality` | framework evidence | 2 |
| `regression` | `code_quality` | replay target checks and store, Semgrep runs, custom rules, reports, route authorization | 3 |

`regression` is the module most tied to another. Before Phase 3, `release-gate` could not run without Assessment's code, whatever the manifest said.

**What Phase 3 starts from.** 96 crossings in 49 files, between 36 pairs of modules, measured at `17da6e65`. Ten pairs import each other. A simulation of T31 to T38 on the import check's own data removes 49 crossings and brings 4 back in other files, which leaves 51 in 27 pairs. Three pairs still read each other: `check-ins` and `frontend`, `frontend` and `test-checks`, `regression` and `test-checks`.

Those 51 are real: one feature reads another's results, such as a handoff brief that lists release baselines. `requires` cannot hold them. It would form cycles (F2), and 10 of the 12 optional modules would each switch on at least 9 of the 12. T39 lists them as `uses` instead: 45 entries in 27 pairs, for 51 links. All of them are inside functions.

**What Phase 4 starts from.** Measured at `65fe7f4e`:

- **What it saves.** The routes of all modules together take about 25 MB more idle memory than the core alone (255 against 229 MB). Only `runtime` has containers of its own. Phase 4 is therefore about which features run and which pages appear, not about cost.
- **Boundaries hold.** Loading the core with the modules of `developer`, `team` or `release-gate` loads no file of a module that is off.
- **Routes.** 417 in all: 70 in core files, 56 in `main.py`, 4 of FastAPI's own, 287 in the 12 modules. 13 of those in `main.py` are chat's.
- **Agent tools.** 27: 12 of the core, 5 each of `frontend` and `code-quality`, 4 of `test-checks`, 1 of `regression`.
- **Timed work.** Six of the nine timers in `main.py` belong to a module: three to `runtime`, two to `check-ins`, one to `frontend` (contract URLs).

Hazards for whoever moves the code:

- **Worker image.** @api/analyzer-worker/Dockerfile copies app files one by one. A moved helper that is not copied breaks the worker while every API test passes; T21 adds the check and T24 relies on it.
- **Stored data.** Worker settings and reports live in `code_quality.sqlite`. Moving code must not move or rename that file.
- **Indexing never fails because of a hook.** Contracts run before gate checks today, and neither can fail indexing. T23 keeps both properties on all three indexing paths: queued Git jobs, browser uploads, and a new vector generation.
- **Framework evidence registers Assessment checks at import.** T26 moves only the two collector helpers; the list of checks stays in Assessment. Importing the new file must not import a check.
- **A module that fails to load still protects its revisions.** If its kept revisions cannot be registered (F3), cleanup must not run, or it removes what a baseline, report or handoff needs.
- **Order of revision hooks.** Contracts are read before the release gate starts its checks. T43 keeps that order through the order of the manifest.
- **The CI step stops on a 404.** `ide/ci/release-gate/release-gate.sh` calls `curl -f`, so a disabled gate ends the job with a curl error, not `incomplete`. It never passes, but clause 5 needs a change to the script in Phase 5. Pipelines with an older copy keep the curl error.
- **Page addresses do not follow modules.** Check-ins and data checks live under `/api/runtime/…`, and Git sources under `/api/code-quality/…`. Phase 5 must map routes one by one, never by prefix.
- **Open PRs.** A PR written before Phase 4 may still register a module in `main.py`. Whichever merges second moves that registration into the module's entry file, as was done on 2026-12-26 for #176 (stored-revision hook, interrupted contract reviews).
- **Removal must not depend on a module being on.** T29's registrations (`remove_with_revision`, `keep_revisions`) are in each entry file's `keep_data`, which runs also for a module that is off. A new one must go there, not in `start`. Otherwise removing a revision leaves that module's data behind, and cleanup removes revisions its reports or holds protect.
- **A removal that fails part-way is retried.** Today a revision stays `deleting` until every store answered. A registered removal that raises must keep it there.
- **Registration happens in `main.py`.** Code that imports `agent_tools` without it sees core tools only, so tests of the app's tools import `main`, at the top of the file: a first import inside a test that has replaced a registry loses the registrations. When Phase 4 switches a module off, its tools go with it, but its run recovery stays registered.
- **Tests patch the old paths.** Moved names have to be patched where they are used now; a patch on an old path can pass without testing anything. Old modules keep no re-exports.

## Acceptance Criteria

- Phase 1: `index` calls no feature module when a revision becomes ready, `lsp` imports none, and `inspection` no longer imports `code_quality`.
- Phase 2: the core imports no module, and the crossings list holds only imports between modules.
- Phase 2: every API method and path is the same as before, and the worker image still copies every file its code imports.
- Phase 3: the crossings list is gone, every link between modules is declared as `requires` or, by exact file, as `uses`, and the import check fails on any other.
- Phase 3: every API method and path is the same as before, and saved targets, custom rules and tool reports are read from the same database file.
- Phase 4: every API method and path is the same as before with `DIA_MODULES` unset.
- Phase 4: with `DIA_MODULES=release-gate`, the API serves no chat route, indexing and the Knowledge base's calls work, and the gate can still reach `pass`.
- Phase 5: with `DIA_MODULES=release-gate`, a chat request answers `module_disabled` and the CI gate step returns an outcome.
- Phase 5: with `DIA_MODULES=team`, the app opens the Knowledge base, and no page shows a raw "Not Found" or a call that failed because a module is off.
- Phase 5: with `DIA_MODULES=developer`, the CI gate step reports `incomplete` with the module's name, and recording a deployed commit passes with a warning.
- With `DIA_MODULES` unset, routes, views and agent tools match today's install.
- The existing API test suite passes after each task, with no change to paths, response shapes or stored data.

## Dependencies

- @.archcore/modules/one-codebase-optional-modules-over-shared-core.adr.md: still `proposed`; Phases 1 to 3 hold under any outcome that keeps one codebase.
- @docs/architecture.md: the import rules this plan makes testable. It also requires vectors before a revision is `ready`, so the core keeps Qdrant.
- @.archcore/code-quality/remote-analyzer-worker.spec.md: the worker behavior T21, T24 and T29 must preserve.
- @.archcore/code-quality/revision-removal.spec.md: the removal and cleanup rules T29 must preserve; its Surface names the files T29 moves.
- @.archcore/release/release-gate-automation.spec.md: the automatic gate checks T23 must preserve.

## Declared Delta

- `amend` — @.archcore/modules/optional-modules.spec.md: the catalog gains the packages it omits (check-ins, handoff, test guard, bootstrap, data management, live scanner), and the Qdrant question closes as "the core keeps it".
- `amend` — @.archcore/modules/one-codebase-optional-modules-over-shared-core.adr.md: enforced boundaries, not a smaller footprint, become the answer to "hard to maintain".
- `amend` — @docs/architecture.md: the dependency rules name the core, the modules and the import check.
- `amend` — @.archcore/code-quality/revision-removal.spec.md: Surface names the new files, and features register what they remove or keep (T29).
- `amend` — @.archcore/modules/optional-modules.spec.md: clause 19 allows links listed under `uses`; clauses 26 and 27 say what such a link does when the other module is off (T39 and T44).
- `amend` — @.archcore/modules/optional-modules.spec.md: bundles follow the audience, and the audience hides no page (clause 7).
- `amend` — @.archcore/modules/one-codebase-optional-modules-over-shared-core.adr.md: `uses` by exact file, and the two alternatives turned down.
- `amend` — Specs whose Surface names a file T31 to T38 move, such as @.archcore/regression/regression-check.spec.md and @.archcore/release/release-readiness-gate.spec.md: the new paths, in the task that moves the file.
- `amend` — @.archcore/modules/optional-modules.spec.md: clauses 28 to 32 and F7 say what the web app, the web server and the CI step do with a module that is off (T46 to T49).
- `amend` — @.archcore/release/release-readiness-gate.spec.md: the CI step's answer while the gate is off, and gate actions shown only to operators (T47 and T50).
- `preserve` — Paths, response shapes, stored data, and worker and gate behavior during Phases 1 to 3.

## Clarifications

- 2026-12-13: Platform team feedback ("hard to maintain, split it into separate tools") started this plan; the ADR records why it stays one codebase.
- 2026-12-14: features split by audience (developer, team, both).
- 2026-12-25: the user put boundaries first and deferred the installer questions, the planner and My commits. The Makefiles show `just up-lite` already starts the six containers the release-gate-only deployment targeted, so switching modules off saves no further containers there.
- 2026-12-25: the drafted package map (T20) puts data management in the core, because several modules use its store paths; Sentry in `check-ins`, because its issues become check-ins and it needs no Runtime container; and the test bootstrapper with the agent-test checks, because they import each other. The user confirmed these three on 2026-12-25, after seeing the crossings each alternative would cause, and then the full map of 13 modules, with `data-checks` separate from `schema`.
- 2026-12-25: Phase 1 was merged into `release.1.10.0`. Phase 2 was then split: it now ends when the core imports no module, and Phase 3 takes the links between modules. The later phases moved up by one number.
- 2026-12-25: the user chose how a module declares that it reads another one only when it is there: a `uses` list of exact files. Turned down: listing whole modules, and no direct links at all. Phase 3 was then expanded into T31 to T39.
- 2026-12-26: Phase 3 was merged into `release.1.10.0`, and Phase 4 was expanded into T40 to T45. It was split, because all of it would be more than six tasks: Phase 4 now ends with the API, Phase 5 takes the web app and the CI step, and the deferred work became Phase 6.
- 2026-12-26: the user chose bundles by audience, `runtime` excepted, and that nobody loses a page because of their role.
- 2026-12-26: Phase 4 was merged into `release.1.10.0`, and Phase 5 was expanded into T46 to T51. Each web route names its module in code; turned down: a list of web addresses in the manifest, which would have to follow 377 routes. The user chose that recording a deployed commit passes with a warning while the gate is off.
- 2026-12-25: tasks T1 to T8 and T10 to T19 of the earlier version were removed unproven; their identifiers are not reused. T9 is the same import check, moved first.
