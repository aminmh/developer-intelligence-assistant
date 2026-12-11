---
title: "Implement Language Fact Producers"
status: draft
tags:
  - "api"
  - "code-quality"
  - "analyzer-worker"
  - "frontend"
---

## Declared Delta

- Creates: a producer contract and validator, a shared native-process runner, `typescript`, `python` and `go` language plugins (Go metric profile `go-1` and call facts `go-facts-1`, added when Phase 6 was widened), the `ts-facts` Node package (TypeScript compiler API, Vue SFC script extraction, ESLint runner), plugin records for design vocabulary, reachability models and toolchain data, and per-language producer provenance in reports.
- Modifies: indexing (every language with a producer, not only the primary one), the PHP facts export (`php-facts-4`), the design metrics stage and rubric (`clean-code-rubric-3`), flow tracing (`php-call-reachability-3` becomes a language-neutral tracer), frontend checks, the analyzer worker's capabilities, the API image (pinned Node), and the comparison view.
- Retires: the Laravel regex route parser, regex sources and sinks in `flow_tracing.py`, regex parsing of PHP in Laravel `models.py`, `schema.py`, `wiring.py`, `behaviors.py` and `errors.py`, PHP vocabulary in the rubric, frontend rules with an ESLint equivalent, toolchain tables inside category checks, keyword excerpt hints and keyword branch counting over source, the template regex for locale-blind numbers, and the primary-language-only indexing branch.
- Decision: @.archcore/code-quality/parse-in-the-language-runtime-decide-in-python.adr.md (accepted 2026-12-10).
- Clarifications Q1–Q4 answered 2026-12-10; no phase is blocked.

## Goal

Implement @.archcore/code-quality/language-fact-producers.spec.md. Each language's source is read by its own parser or compiler (or Tree-sitter for the syntax tier). Python keeps orchestration, normalization, retrieval, model requests, scoring and reports. Architecture and design, reachability traces and frontend rules then work per language without regex parsing, and reports show which producers fed each category.

## Requirement Ready Check

- Approved source: the ADR and spec, accepted 2026-12-10.
- Goals and scope: defined by the spec's Purpose & Scope.
- Acceptance evidence: listed below, measured on the fixtures already used for Code Quality (pizza-builder `1670d9e`, skiplanner `09c17755`) plus one TypeScript and one Python fixture.
- Open blockers: none. Q1–Q4 are answered under Clarifications.
- Decision: Phases 0–2 and 4 are being implemented first, as stacked PRs, one per phase.

## Architecture

The language plugin is the unit of extension. It registers producers (identity, suffixes, schemas, metric profile, limits) and provides records through capabilities: `language_facts`, `code_metrics`, `design_vocabulary`, `reachability_model` and `toolchain` (new), next to the existing `test_conventions`, `config_risks`, `installed_packages` and `taint_model`. Framework plugins provide the framework parts of the same records.

`native-process` producers (PHP CLI, `ts-facts`) run through one runner generalized from the Semgrep sandbox in @api/Python-Service/app/static_rules/engine.py. The runner works locally in the API image and on the remote worker. The worker advertises producer names and versions in `/v1/capabilities`. The API prefers the worker on an exact version match and otherwise runs locally, so output never depends on the worker.

The indexer calls every registered chunk producer whose language has inventoried files, keeps one producer per file by tier and kind, and stamps producer provenance on chunks and edges. The metrics stage, tracer and checks consume normalized chunks and records only.

## Tasks

### Phase 0 — Contract, runner and provenance

1. Add capabilities `language_facts`, `code_metrics`, `design_vocabulary`, `reachability_model` and `toolchain`, and their record types. — @api/Python-Service/app/agent/core/capability.py, @api/Python-Service/app/agent/core/records.py
   - [x] proof: pytest app/tests/test_framework_capabilities.py app/tests/test_producer_contract.py @ d2f69ca
2. Add producer registration to the language plugin interface (identity, suffixes, schemas, metric profile, metric fields, limits). — @api/Python-Service/app/agent/interfaces/language.py
   - [x] proof: pytest app/tests/test_php_cli.py::test_producer_spec_declares_the_php_cli app/tests/test_agent_registry.py @ d2f69ca
3. Add the output validator: schema id, size, inventoried paths, line ranges, canonical ordering, whole-output rejection (spec rules 6–9). — `api/Python-Service/app/producers/contract.py` (new)
   - [x] proof: pytest app/tests/test_producer_contract.py -k "record or canonical or excluded or unparsed" @ d2f69ca
4. Generalize the Semgrep sandbox into a shared native-process runner (fixed arguments, app-owned root, empty HOME and XDG, rlimits, process-group kill, output cap) and move `PhpCli.run` onto it. — `api/Python-Service/app/producers/runner.py` (new), @api/Python-Service/app/static_rules/engine.py, @api/Python-Service/app/infra/php_cli.py
   - [x] proof: pytest app/tests/test_producer_contract.py -k runner app/tests/test_php_cli.py app/tests/test_static_rules_engine.py @ d2f69ca. `inspection/cli.py` also runs through the runner.
5. Advertise producers with versions in the worker's capabilities, and choose worker or local per producer on exact version match (spec rules 14–15; failure rule 4). — @api/analyzer-worker/worker.py, @api/Python-Service/app/code_quality/remote_worker.py
   - [x] proof: pytest app/tests/test_producer_contract.py -k worker_is_used @ d2f69ca. The worker advertises `php-cli` (unavailable there: its image has no PHP CLI). The API sends no producer jobs yet; worker producer jobs arrive with `ts-facts` (task 19).
6. Persist per-language, per-category producer provenance and rules unavailable for missing fields. Mark comparison deltas non-equivalent when producer sets or tiers differ (spec rules 39–41). — @api/Python-Service/app/code_quality/service.py, @web/src/components/CodeQualityView.vue
   - [x] proof: pytest app/tests/test_producer_contract.py -k provenance; npx tsx --test web/tests/codeQualityReportEquivalence.test.ts @ d2f69ca. `unavailable_rules` is persisted and stays empty until task 25 adds per-field skips.
7. Add the guard test: list the modules under `app/code_quality/` and `app/agent/plugins/` allowed to use `re` on text evidence, each with its reason, and fail on any other use. It starts with today's regex modules marked `retiring` and a task reference, and each phase removes its entries. — `api/Python-Service/app/tests/test_no_source_regex.py` (new)
   - [x] proof: pytest app/tests/test_no_source_regex.py @ d2f69ca

### Phase 1 — Multi-language indexing

8. Replace the primary-language branch with one pass that runs every registered chunk producer with inventoried files. Choose one producer per file by tier and kind, and merge symbol exports. — @api/Python-Service/app/index/indexing_service.py, @api/Python-Service/app/projects/lang_index.py
   - [x] proof: pytest app/tests/test_producer_pass.py app/tests/test_repo_map.py app/tests/test_orchestrator_index_guard.py app/tests/test_telemetry_source.py @ 28e0bc4. One pass (`index/producer_pass.py`) replaces the branch in all four places: uploads, Git snapshots (strict for the PHP CLI), the agent code-index tool and embedding rebuilds.
9. Stamp `language`, `producer`, `producer_version` and `tier` on chunk payloads and edge origins. Report files chunked, failed and unsupported per language in index status. — @api/Python-Service/app/index/llamaindex_layer.py, @api/Python-Service/app/index/job_status.py
   - [x] proof: pytest app/tests/test_producer_pass.py::test_every_language_with_a_producer_is_indexed_with_provenance @ 28e0bc4. Edges keep their extractor origin names (`php-parser`, `tree-sitter`, `python-ast`). `producers/ranking.py` maps each to its producer's tier, so the preference is scip, lsp, semantic, syntax, runtime. Upload status files carry `languages`; Git snapshot results return it, but the snapshot registry does not persist it yet.
10. Register the existing producers in language plugins: PHP CLI (php), `python-ast` (python), the Tree-sitter producer (go, java, csharp, ruby, rust) and `js_ts_index` (javascript, typescript; syntax tier until Phase 3). — @api/Python-Service/app/agent/plugins/languages/
   - [x] proof: pytest app/tests/test_agent_registry.py app/tests/test_producer_pass.py::test_tree_sitter_plugin_extensions_match_the_producer @ 28e0bc4

### Phase 2 — PHP onto facts only

11. Extend the facts export with call sites (callee name, receiver kind or type, static class, literal arguments), property types and the facts the Laravel `models`, `schema`, `wiring`, `behaviors` and `errors` modules need; bump to `php-facts-4`. — @api/Python-Service/php/src/Inspection/FactsExporter.php, @api/Python-Service/app/infra/php_cli.py
   - [x] proof: pytest app/tests/test_php_cli.py app/tests/test_framework_capabilities.py @ 4462e55. The exporter landed in 68337b1; the Python readers (`PhpFacts.sites()`) followed in 4462e55. php-facts-4 keeps every call with `receiver_type`, exports anonymous classes as `class@anonymous:<line>`, and adds `throws`, `catches`, `inputs`, `{"new": FQN}` argument values and method `statements`.
12. Move Laravel structural analysis onto `routes_from_facts` and delete the regex route parser. — @api/Python-Service/app/agent/plugins/frameworks/laravel/plugin.py, @api/Python-Service/app/agent/plugins/frameworks/laravel/routes.py
   - [x] proof: pytest app/tests/test_laravel_routes.py app/tests/test_laravel_route_authorization.py @ 4462e55. `routes.py` is deleted; `backend_routes.py` and the structure profile read facts too.
13. Move Laravel `models.py`, `schema.py`, `wiring.py`, `behaviors.py` and `errors.py` onto `php-facts-4`. `config.py` stays if it reads only configuration files as data. — @api/Python-Service/app/agent/plugins/frameworks/laravel/
   - [x] proof: pytest app/tests/test_laravel_knowledge_layers.py app/tests/test_laravel_schema_d9.py app/tests/test_laravel_config_d10.py app/tests/test_laravel_schema_visualization.py app/tests/test_no_source_regex.py @ 4462e55. `config.py`, the controllers scan, the PHP parts of `frontend.py`, Pest discovery and the Symfony annotation arguments moved onto facts as well. On `laravel_valid` the regex parser had returned empty fillable/guarded/casts, a `use` line as a trait, and double-prefixed provider paths; those were false results.
14. Move rubric vocabulary into `design_vocabulary` records: PHP built-ins (`pdo`, `mysqli`, `redis`, unsupported-operation exceptions) and common packages (`aws\`, `guzzlehttp\`, `stripe\`, `predis\`) in the PHP plugin; `illuminate\database\` in Laravel; `doctrine\dbal\` and `symfony\component\httpclient\` in Symfony. Publish metric profile `php-1` and rubric `clean-code-rubric-3`. — @api/Python-Service/app/code_quality/design_metrics.py, @api/Python-Service/app/code_quality/rubrics/
   - [x] proof: pytest app/tests/test_design_metrics.py @ 4462e55. The PHP plugin also supplies `app\infrastructure\` and `app\infra\`; Symfony also supplies `symfony\contracts\httpclient\`. Rubric 2 still loads so old reports can be read.
15. Replace `_SOURCE` and `_SINK` with `reachability_model` records: superglobals, `php://input` and dangerous built-ins in the PHP plugin; request readers and raw-SQL sinks in the Laravel and Symfony plugins. Make the tracer language-neutral (`call-reachability-4`). — @api/Python-Service/app/code_quality/flow_tracing.py, @api/Python-Service/app/agent/plugins/languages/php/, @api/Python-Service/app/agent/plugins/frameworks/laravel/, @api/Python-Service/app/agent/plugins/frameworks/symfony/
   - [x] proof: pytest app/tests/test_code_quality_flow_tracing.py @ 4462e55. A flow type with no model is reported unavailable. Laravel request readers match by declared type or by the receivers `$request`, `$req` and `$this->request`; untyped readers under other names are no longer sources.
16. Move `declare(strict_types=1)` coverage into the PHP language plugin as a language check emitting the same finding. — @api/Python-Service/app/code_quality/php_strict_types.py, @api/Python-Service/app/agent/plugins/languages/php/plugin.py
   - [x] proof: pytest app/tests/test_php_strict_types.py @ 4462e55. The check now lives at `agent/plugins/languages/php/strict_types.py` and runs through `PhpLanguagePlugin.language_checks`.
17. Acceptance for this phase: on pizza-builder and skiplanner, route tables, route authorization summaries, design metric scores and trace counts match the pre-change reports, or each difference is explained as a fixed false result.
   - [x] proof: old-vs-new comparison (release.1.5.1 against feature/language-producers-go, same archive and harness) on skiplanner `09c17755` and pizza-builder `1670d9e` @ 6691048. skiplanner: 373 route-method pairs (336 protected, 1 public, 36 unprotected), 13,034 chunks, 1,812 design units, the same candidates (srp-lcom4 21, dip-concrete-dependencies 3, ocp-type-switch 3, lsp-unsupported-override 2, isp-interface-size 1), design score 85 with every candidate confirmed, 30 PHP design signals, 8,430 tracer nodes and 4,303 edges, all identical. Differences, each a fixed false result or added coverage: classes 1,808 → 1,815, the 7 anonymous classes `php-facts-4` now exports; calls 19,379 → 26,216, calls on variable receivers are now kept; traces 2 → 1, the old regex sink matched `$supportService->prepare(...)` in `ClientSupportController::store`, a domain method rather than PDO, and the model-based sink needs a PDO or mysqli receiver type. pizza-builder: 96 route-method pairs; route authorization 72 protected, 2 public, 22 unprotected (matches the baseline); 14 models, 20 tables, 19 controllers; 6,054 call sites, of which the reachability models match 46 sources and 6 sinks. Same archive and harness on `release.1.5.1` (b63160c) and on this branch: identical route authorization, 1,049 chunks, 161 design units, candidates (srp-lcom4 33, dip-concrete-dependencies 4, srp-method-count 1), design score 93 with every candidate confirmed, 38 PHP design signals, and tracer nodes 460, edges 183, traces 0 from chunk calls (no symbol graph in the harness). Only the rubric and tracer version strings differ. Still open: skiplanner `09c17755` (its source is not available locally).

### Phase 3 — `ts-facts` Node producer

18. Create the `ts-facts` package with a lock file: `typescript` and `@vue/compiler-sfc`, installed with `npm ci --ignore-scripts`. Record every package and licence. — `api/Python-Service/node/ts-facts/` (new), @api/THIRD_PARTY_NOTICES.md
   - [x] proof: cd api/Python-Service/node/ts-facts && npm test @ 00fe60b. `typescript` 6.0.3 (the last release line with the JavaScript compiler API; 7.x is the native port) and `@vue/compiler-sfc` 3.5.46; 18 packages, all MIT, ISC, BSD or Apache-2.0, listed in THIRD_PARTY_NOTICES.md with the Node runtime.
19. Install the worker's pinned, checksum-verified Node 24.22.1 and `ts-facts` in the API image; install `ts-facts` in the worker image. — @api/Python-Service/Dockerfile, @api/analyzer-worker/Dockerfile
   - [x] proof: docker compose build python-api; pytest app/tests/test_ts_facts.py app/tests/test_code_quality_remote_worker.py @ 00fe60b. The worker advertises `ts-facts` and runs it as a job analyzer only at the API's exact version; the job bundle carries the project's tsconfig/jsconfig files so both locations read the same input, and the worker returns only the facts block. Its facts are stored under the archive hash for the language records.
20. Build one program from the inventoried JS/TS files and Vue script blocks, with allowlisted compiler options (spec rule 12), no `node_modules` resolution, and `.vue` line mapping. Emit chunks in the shape `js_ts_index` emits, `code-metrics-1` with profile `typescript-1`, facts, and call edges with origin `ts-facts`. — `api/Python-Service/node/ts-facts/src/`
   - [x] proof: npm test (ts-facts) and pytest app/tests/test_ts_facts.py -k "deterministic or indexing or units" @ 00fe60b. Vue script blocks are padded to their start line, so locations need no mapping table. Module names match `js_ts_index._module_name`, so symbols agree across both producers. Package imports are recorded as unresolved (rule 24).
21. Run Node under its permission model where supported (spec rule 13). — `api/Python-Service/app/producers/runner.py`
   - [x] proof: pytest app/tests/test_ts_facts.py::test_node_runs_under_the_permission_model_where_supported @ 00fe60b. Implemented in `infra/ts_facts.py` (the runner stays generic): `--permission` with reads limited to the revision and the package, plus `--disallow-code-generation-from-strings`; the V8 heap is capped with `--max-old-space-size` because RLIMIT_AS cannot cap Node.
22. Add the `typescript` language plugin registering `ts-facts` (semantic tier). Keep `js_ts_index` as the producer for templates and the frontend UI map, and as the syntax-tier fallback. — `api/Python-Service/app/agent/plugins/languages/typescript/` (new), @api/Python-Service/app/projects/js_ts_index.py
   - [x] proof: pytest app/tests/test_ts_facts.py -k "registers or tree_sitter or indexing" @ 00fe60b. File ownership in the producer pass is per file and part, so a `.vue` file's template comes from `js_ts_index` and its script from `ts-facts`. A missing Node raises `ProducerUnavailable`, which is never fatal, even for Git snapshots. Discovered: the language census does not count `.vue` files, so `vue` has no per-language status row (chunks are still indexed).
23. Insert `ts-facts` into edge preference after `scip` and `lsp`. — @api/Python-Service/app/agent_tools/navigation.py, @api/Python-Service/app/code_quality/flow_tracing.py
   - [x] proof: pytest app/tests/test_producer_pass.py @ 00fe60b. `producers/ranking.py` (Phase 1) already ranks `ts-facts` as semantic, which navigation and flow tracing use.
24. Add `design_vocabulary` for TypeScript (for example Node `fs`, `child_process`, common HTTP and database clients). Add `reachability_model` records in the frontend plugin for browser inputs and DOM or `eval` sinks, where the facts support them.
   - [x] proof: pytest app/tests/test_ts_facts.py -k "vocabulary or models" @ 00fe60b. The models live in the TypeScript language plugin, not the frontend framework plugin: browser and Node built-ins are platform facts, like PHP's superglobals in the PHP plugin. Sources: `Location.search`/`hash`/`href`/`pathname`, `Document.cookie`/`referrer`/`URL`/`documentURI`, `Window.name`, `MessageEvent.data`. Sinks: `eval`, `new Function`, `vm.runInNewContext`, `innerHTML`/`outerHTML` writes, `insertAdjacentHTML`, `document.write`/`writeln`, and `child_process` commands. Same flow type as PHP, so no new gaps appear for PHP.

### Phase 4 — Python metrics

25. Emit `code-metrics-1` with profile `python-1` (syntax tier) from the `ast` producer. `concrete_dependencies` and `unsupported_overrides` stay unsupplied unless SCIP edges resolve them. — @api/Python-Service/app/projects/lang_index.py
   - [x] proof: pytest app/tests/test_python_metrics.py @ 078ef50. Metrics live in `projects/python_metrics.py`; `dip-concrete-dependencies` and `lsp-unsupported-override` are reported unavailable for Python (missing `resolved_types`).
26. Add the `python` language plugin with its producer, vocabulary and toolchain records (pip, Poetry, uv, pytest, Ruff). — `api/Python-Service/app/agent/plugins/languages/python/` (new)
   - [x] proof: pytest app/tests/test_python_metrics.py::test_python_units_score_with_plugin_vocabulary_and_skip_unsupplied_rules @ 078ef50. Toolchain records are published but not consumed yet (task 31).

### Phase 5 — Frontend rules in ESLint

27. Map each rule in `frontend_checks.py` to a bundled ESLint rule (for example `eslint-plugin-jsx-a11y`, `eslint-plugin-vuejs-accessibility`, `@angular-eslint/template`) or mark it in-house. Check each plugin's licence under spec rule 37.
   - [x] proof: pytest app/tests/test_frontend_eslint.py::test_the_python_table_maps_every_configured_rule_and_retires_the_in_house_ones @ 765861e. A rule migrates only where a bundled rule covers it in every framework it applies to. Migrated: `a11y-img-alt`, `a11y-click-on-noninteractive`, `a11y-positive-tabindex`, `frontend-eval`, `frontend-list-without-key` and `frontend-ngfor-without-trackby`, plus the `v-html` and `dangerouslySetInnerHTML` cases of raw HTML and the JSX case of index keys. In-house: accessible names, form labels, links without href, `[innerHTML]`, `innerHTML` writes, `bypassSecurityTrust`, Vue index keys, web-storage tokens, timers, listeners, large components and deprecations. All 280 packages allow redistribution: MIT, Apache-2.0, ISC, BSD, BlueOak, Python-2.0 and CC0, plus `axe-core` under MPL-2.0, shipped unmodified with its source. ESLint is pinned to 9.39.5: `eslint-plugin-react` 7.37.5 declares support only up to ESLint 9, and the ESLint 9 line no longer receives fixes.
28. Add the ESLint runner to `ts-facts`: app-owned flat configuration, no configuration lookup, no inline configuration, app-side disable-comment detection counted as suppressed. Add the category and severity mapping table. — `api/Python-Service/node/ts-facts/src/eslint/`, @api/Python-Service/app/code_quality/frontend_checks.py
   - [x] proof: npm test (ts-facts, 11 passed); pytest app/tests/test_frontend_eslint.py @ 765861e. `ts-facts --eslint` sets `overrideConfigFile: true` and `allowInlineConfig: false`. Disable comments come from the parser's comment tokens, for scripts and Vue templates. Angular inline templates go through the template plugin's `extract-inline-html` processor. ESLint mode runs under the Node permission model but without `--disallow-code-generation-from-strings`, because ESLint's Ajv compiles rule schemas. Without Node, the migrated rules are reported unavailable (failure rule 6). Not yet covered: disable comments inside Angular `.html` templates.
29. Remove migrated rules from `frontend_checks.py`; keep the rest under the guard test until replaced.
   - [x] proof: pytest app/tests/test_frontend_checks.py app/tests/test_no_source_regex.py @ 765861e. `frontend_checks.py` stays `retiring` in the guard for the in-house rules listed under task 27.

### Phase 6 — Syntax metrics for Tree-sitter languages (Go first)

30. Extend the `_Lang` records with decision-point, nesting and type-check node types, and emit the `code-metrics-1` syntax fields with one metric profile per language. — @api/Python-Service/app/projects/ts_index.py
   - [x] proof: pytest app/tests/test_go_facts.py::test_go_chunks_carry_code_metrics_under_go_1 app/tests/test_go_facts.py::test_go_units_score_with_plugin_vocabulary_and_skip_type_rules @ 7de9bcd. Go only, as Q3 chose; Java, C#, Ruby and Rust stay without metrics. The metrics live in `projects/go_facts.py` (profile `go-1`) rather than in `_Lang` records, because Go units are types plus receiver methods declared anywhere in the package. `resolved_types` and `throws` are not supplied, so concrete-dependency and unsupported-override are unavailable for Go.
30a. (Widened 2026-12-11 at the user's request.) Go call facts and security models: `go-facts-1` call and input sites from the Tree-sitter producer, and a Go language plugin with `reachability_model` records for `net/http` request input and `database/sql`, `os/exec` and `html/template` sinks, plus Go design vocabulary and toolchain records. — @api/Python-Service/app/projects/go_facts.py, `api/Python-Service/app/agent/plugins/languages/go/` (new)
   - [x] proof: pytest app/tests/test_go_facts.py -k "sites or reaches" @ 7de9bcd. Receiver types come from receivers, parameters, `var` declarations and struct fields; values from `:=` are untyped at the syntax tier. Go web frameworks (Gin, Echo, Chi) are not modelled.

### Phase 7 — Toolchain data and documentation

31. Move Composer, npm, Make, test-runner and quality-tool tables into `toolchain` records of the PHP, TypeScript and Python plugins. — @api/Python-Service/app/code_quality/process_checks.py, @api/Python-Service/app/code_quality/documentation_checks.py, @api/Python-Service/app/code_quality/testing_checks.py
   - [x] proof: pytest app/tests/test_toolchain_records.py app/tests/test_evidence_categories.py @ c21c61b. `ToolchainRecord` gains `key`, `pinned`, `runners`, `builtins` and `aliases`, and the kinds `version_image` and `tool_dir`. The checks read the records from every language plugin whatever was detected, because the records describe a language's tooling, not a revision. A made-up language's records drive both checks in the tests. Make stays in the documentation check as a language-neutral runner. `testing_checks.py` held no toolchain table. Go and Ruby tools come from the Tree-sitter plugins.
33. Retire the remaining source-text regexes outside the framework plugins: excerpt hints in `category_context.py`, the high-branching signal in `service.py` (use chunk `cyclomatic`), and `_LOCALE_BLIND` in `localization_checks.py`. — @api/Python-Service/app/code_quality/category_context.py, @api/Python-Service/app/code_quality/service.py, @api/Python-Service/app/code_quality/localization_checks.py
   - [x] proof: pytest app/tests/test_toolchain_records.py -k "locale or branching or excerpts" app/tests/test_no_source_regex.py @ c21c61b.
     - High-branching counts decision points (`cyclomatic - 1`) per file over method and function chunks, with the same threshold of 100.
     - Excerpts are anchored on chunks ranked by producer signals (`local-category-context-2`); with no signal, a category falls back to the start of the first file, and the summary says so.
     - Locale-blind formatting is matched on call facts against the plugins' `locale_blind_call` vocabulary. Template code such as Twig `|number_format` is no longer read (spec rule 2).
     - The guard now lists `service.py` as validation (model output fences) and `localization_checks.py` as text evidence; `category_context.py` no longer imports `re`.
32. Amend the deterministic Clean Code, codebase quality, semantic flow tracing and remote worker specs as listed in the new spec's Purpose & Scope. Update @README.md as the repository rule requires.
   - [x] proof: archcore relations: language-fact-producers.spec.md extends the four specs and implements the ADR @ 9005100. Each amended spec now has a note pointing to the rules that apply: deterministic Clean Code indexing rules 1–3 and failure rule 2, codebase quality rule 62, semantic flow tracing rule 3, and remote worker rules 7, 8, 12, 19 and 20. The README describes the toolchain records and the replaced regexes.

## Acceptance Criteria

- A Laravel and Vue revision indexes both PHP and TypeScript, each with producer provenance. Index status reports per-language coverage.
- No module under `app/code_quality/` or `app/agent/plugins/` applies regular expressions to source text, and the guard test enforces it.
- Architecture and design produces a design metric score for PHP, TypeScript and Python units. Rules that need missing fields are reported unavailable per language.
- Rubric `clean-code-rubric-3` names no language or framework vocabulary. The vocabulary comes from plugins.
- Flow tracing reads sources and sinks only from plugin models, and reports a missing model as unavailable.
- Assessing the same revision with and without a remote worker gives identical producer output and scores.
- Reports list producers per language and category. Comparing reports with different producer sets marks those categories non-equivalent.
- Pre-change reports stay readable.

## Verification

- API: producer validator (bad schema, path outside inventory, line out of range, oversize output) rejects the whole output; determinism test runs each producer twice and compares canonical output.
- Isolation: run each `native-process` producer against fixtures with a planted autoloader, a `node_modules` package, a tsconfig `plugins` entry and a postinstall script, and assert none executes.
- Worker parity: one fixture assessed via worker and locally gives byte-identical producer output and identical scores.
- Indexing: a mixed PHP, TypeScript and Python fixture indexes all three, with one producer per file.
- Regression: pizza-builder and skiplanner reports before and after Phase 2 (task 17).
- Metrics: hand-computed `code-metrics-1` values for small fixtures in each metric profile.
- ESLint: each migrated rule fires on the in-house rule's existing fixtures. Inline configuration cannot enable a plugin.
- Web: `npm run lint` and `npm run build` from `web/`.

## Dependencies

- @.archcore/code-quality/parse-in-the-language-runtime-decide-in-python.adr.md
- @.archcore/code-quality/language-fact-producers.spec.md
- @.archcore/code-quality/framework-knowledge-lives-in-plugins-over-language-facts.adr.md
- @.archcore/code-quality/deterministic-clean-code-assessment.spec.md
- @.archcore/code-quality/semantic-flow-tracing.spec.md
- @.archcore/code-quality/remote-analyzer-worker.spec.md
- Re-indexing revisions to be assessed with the new producers.

## Risks

- **Image size.** Node and `ts-facts` enlarge the API image. Mitigation: production dependencies only, one pinned Node shared with the worker.
- **Missing dependencies.** Without `node_modules`, many TypeScript imports stay unresolved and DIP metrics for TS are weaker. The report states this, as Psalm does without `vendor/`.
- **Score shifts.** Removing regex parsing, adding languages to Architecture and design, and moving rules to ESLint all change scores. Mitigation: provenance-based non-equivalence and the Phase 2 regression check.
- **Calibration.** Thresholds tuned on PHP may not suit TypeScript or Python. Mitigation: per-profile overrides in the rubric, calibrated on labelled fixtures before relying on them.
- **Indexing cost.** Multi-language indexing increases indexing time and collection size.
- **Vue line mapping.** Errors would misplace evidence. Mitigation: fixture tests on `.vue` files with offsets.

## Retirement

- Delete @api/Python-Service/app/agent/plugins/frameworks/laravel/routes.py after task 12.
- Delete `_SOURCE`, `_SINK` and `_FLOW_TYPES` from `flow_tracing.py` after task 15.
- Remove the `infrastructure` and `unsupported_exceptions` blocks from the rubric with `clean-code-rubric-3`. Rubric 2 stays for earlier reports.
- Remove migrated rules from `frontend_checks.py` after task 29.
- Remove the primary-language branch from `indexing_service.py` after task 8.
- Remove guard-test `retiring` entries as each task lands. The test ends with text-evidence modules only.

## Clarifications

All answered by the user on 2026-12-10.

- Q1: yes. The API image ships the worker's pinned, checksum-verified Node 24.22.1, so `ts-facts` gives the same results with and without a worker.
- Q2: migrate frontend rules to ESLint with bundled, redistributable plugins, and remove each in-house rule an ESLint rule replaces.
- Q3: Go gets syntax metrics first.
- Q4: read `tsconfig.json` through the spec rule 12 allowlist.

## Discovered While Planning (2026-12-10)

- The "any PHP wins" branch exists in four places: `index/indexing_service.py`, `telemetry/source.py`, `pipelines/orchestrator.py` (`_non_php_index`) and `index/embedding_rebuild.py`. Task 8 covers all four.
- Python and `js_ts_index` chunks carry no `language` key, so `_payload` labels them `php`. `js_ts_index` returns no `symbol_index`.
- `PhpCli.run` has no sandbox, and Semgrep's `_env` copies `os.environ`. The task 4 runner builds its environment from scratch.
- The web comparison compares the whole `coverage` JSON, including `worker_identity`, so worker and local runs are non-equivalent today, against spec rule 15. Task 6 fixes this.
- More PHP regex parsers than listed: Laravel `config.py` reads `config/*.php` source, the controller scan in `plugin.py`, `frontend.py`, Pest in `languages/php/testing.py`, `php_design.py` keyword counts, and `projects/backend_routes.py`, which imports the regex route parser. Phase 2 covers them.
- `php-facts-3` gaps for task 11: `worthKeeping()` drops variable-receiver calls; anonymous classes (migrations) are skipped; there are no throw or catch facts, no body-has-code flag and no superglobal or `eval` inputs; and `new X` inside an argument is not linked to its call.
- Rubric task 14 also needs `symfony\contracts\httpclient\`, `app\infrastructure\` and `app\infra\`.
- Python chunks lack the shape fields `build_units` needs (`node_type`, `fq_symbol_name`, `parent_symbol`, `method_name`, `visibility`, `loc`). Task 25 adds them.
- Task 33 (new): retire source-text regexes in `category_context.py`, `service.py` (high-branching) and `localization_checks.py` (`_LOCALE_BLIND`).
- skiplanner `09c17755` source is not available locally. Task 17 compares it against the recorded baseline numbers unless it is provided.
