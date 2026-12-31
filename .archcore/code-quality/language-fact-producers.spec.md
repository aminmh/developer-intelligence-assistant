---
title: "Language Fact Producers and Language-Neutral Analysis"
status: accepted
tags:
  - "api"
  - "code-quality"
  - "analyzer-worker"
  - "component:code-quality"
---

## Purpose & Scope

This specification defines how source code in any programming language becomes facts, chunks, design metrics and call edges for Code Quality, indexing and agent tools. It also defines how each runtime is executed and isolated, and how reports record which producers contributed. It implements @.archcore/code-quality/parse-in-the-language-runtime-decide-in-python.adr.md.

In scope: the producer contract, producer execution on the API and the remote worker, multi-language indexing, language-neutral design metrics, plugin-provided design vocabulary, reachability models and toolchain tables, the ESLint frontend rule engine, coverage provenance and comparison equivalence.

Out of scope: scoring weights, the evaluator prompt, Semgrep rules, Psalm taint analysis (unchanged, see @.archcore/code-quality/bundled-security-rules-are-redistributable.adr.md), benchmarks, and the choice of which further languages get a producer.

This document amends:
- @.archcore/code-quality/deterministic-clean-code-assessment.spec.md: Indexing rules 1–3 apply to every producer that supplies design metrics, read through rules 25–27 here. Failure rule 2 applies per language, through rule 28 and Failure Behavior rule 1 here.
- @.archcore/code-quality/codebase-quality-assessment.spec.md: rule 62 is satisfied per language and producer, through rules 39–41.
- @.archcore/code-quality/semantic-flow-tracing.spec.md: rule 3 registrations take their sources and sinks from rules 32–34.
- @.archcore/code-quality/remote-analyzer-worker.spec.md: rules 7, 8, 12, 19 and 20 apply to producers run on the worker.

## Surface

- Producer contract, validator and native-process runner: `@api/Python-Service/app/producers/` (new), generalizing the sandbox in @api/Python-Service/app/static_rules/engine.py.
- Language plugins: @api/Python-Service/app/agent/plugins/languages/ (`php`, `typescript`, `python` and `go`, plus generic Tree-sitter plugins), @api/Python-Service/app/agent/core/capability.py, @api/Python-Service/app/agent/core/records.py.
- PHP producer: @api/Python-Service/php/src/CodeParser/, @api/Python-Service/php/src/Inspection/FactsExporter.php, @api/Python-Service/app/infra/php_cli.py.
- Node/TypeScript producer and ESLint runner: `@api/Python-Service/node/ts-facts/` (new); images @api/Python-Service/Dockerfile and @api/analyzer-worker/Dockerfile.
- Python and Tree-sitter producers: @api/Python-Service/app/projects/lang_index.py, @api/Python-Service/app/projects/ts_index.py, @api/Python-Service/app/projects/js_ts_index.py; Go metrics (profile `go-1`) and call facts (`go-facts-1`): @api/Python-Service/app/projects/go_facts.py.
- Indexing: @api/Python-Service/app/index/indexing_service.py, @api/Python-Service/app/index/llamaindex_layer.py.
- Consumers: @api/Python-Service/app/code_quality/design_metrics.py, @api/Python-Service/app/code_quality/flow_tracing.py, @api/Python-Service/app/projects/ui_source/frontend_checks.py, @api/Python-Service/app/code_quality/service.py, @api/Python-Service/app/code_quality/remote_worker.py, @api/analyzer-worker/worker.py, @web/src/components/CodeQualityView.vue.

## Definitions

- **Producer**: a registered component that reads one language's source with that language's own parser or compiler, or with a Tree-sitter grammar. It emits versioned JSON (chunks, facts, metric records, call edges).
- **Producer kind**: `native-process`, a separate process in the language's runtime (PHP CLI, Node `ts-facts`); `native-in-process`, Python's `ast` reading Python; or `tree-sitter`, a grammar plus a per-language node map, run in process.
- **Tier**: `semantic` when the producer resolves names or types across files; `syntax` when it sees one file's syntax only.
- **Producer identity**: `{producer, version, kind, tier, language, schema}`.
- **Source text**: the contents of a file the inventory classifies as source code in a programming language.
- **Text evidence**: configuration, manifests, lock files, CI definitions, documentation, translation catalogs and markup templates, read as data.
- **Metric profile**: a versioned, per-language document (for example `php-1`, `typescript-1`, `python-1`) that defines how a producer maps the `code-metrics-1` fields onto that language's constructs.
- **Language plugin**: the plugin in `agent/plugins/languages/<name>/` that registers a language's producers and provides its language-specific records and checks.

## Normative Behavior

### Layers

1. WHEN any component needs a fact about source text (declarations, calls, attributes, annotations, property access, metrics, references), it MUST obtain it from a registered producer, from the revision's symbol graph, or from a plugin record built from those, and MUST NOT derive it by applying regular expressions to source text.
2. WHEN a check reads text evidence, it MAY parse it in Python. WHEN it reads a markup template, it MUST NOT interpret embedded code expressions except to remove them.
3. Inventory, producer and analyzer selection, normalization, evidence retrieval, model requests, scoring, coverage, reports and comparison MUST run in the Python service. A producer MUST NOT emit scores, weights or rankings.
4. A category check MUST NOT name a language or framework. A check that applies to one language MUST be provided by that language plugin, and one that applies to one framework by that framework plugin; each MUST emit normalized findings.

### Producer contract

5. WHEN a language plugin registers a producer, it MUST declare the producer identity, the file suffixes it reads, the output schemas, the metric profile and metric fields it supplies (if any), and its time, memory and output limits.
6. WHEN a producer returns output, the service MUST validate the schema identifier, total size, that every path names an inventoried, non-excluded file of the revision, and that every line range lies within that file. IF any check fails, THEN the service MUST discard that producer's whole output.
7. WHEN a producer emits records, each record MUST carry its file path, line range and, for declarations, a symbol identity that satisfies the identity rules in @api/Python-Service/app/telemetry/symbols.py.
8. WHEN a producer runs twice on the same files with the same version and configuration, its output MUST be identical after the service orders records by path, start line and symbol identity.
9. WHEN a producer cannot parse a file or resolve a construct, it MUST report the file or construct with counts and at most 100 bounded examples, and MUST NOT omit it silently.

### Execution and isolation

10. WHEN a `native-process` producer runs, the runner MUST use fixed application-owned arguments, an application-owned working root holding only the inventoried source and the producer's own installation, an empty HOME and XDG folders, and time, memory and output limits enforced with a process-group kill.
11. WHEN any producer runs, it MUST NOT load the project's dependency installs or autoloaders (`vendor/`, `node_modules/`), the project's tool or compiler plugins, or configuration that can name executable code, and MUST NOT run project scripts or download anything.
12. WHEN a producer reads compiler settings from a project file, it MUST read only an allowlist of data-only keys declared by the language plugin. For TypeScript: `baseUrl`, `paths`, `rootDirs`, `jsx`, `jsxImportSource`, `target`, `module`, `moduleResolution`, `allowJs`, `checkJs`, `experimentalDecorators`, `emitDecoratorMetadata`, `useDefineForClassFields`, `strict` and its member flags. `extends` MAY follow files inside the revision only, and `plugins` MUST be ignored. The settings for the imports of a file are those of the `tsconfig.json`, else `jsconfig.json`, in its own folder, else in the nearest folder above it inside the revision; one that cannot be parsed is noted and passed over, and one without `baseUrl` and `paths` gives way to the first of its `references` that has them.
13. WHEN the Node runtime runs a producer, it SHOULD run under Node's permission model with file reads limited to the working root and child processes and workers denied, where the pinned Node version supports it.
14. WHEN a project's remote worker advertises a producer with the same name and version as the API's, the API SHOULD run it on the worker. Otherwise the API MUST run it locally when installed, and otherwise report it unavailable.
15. WHEN a producer runs on the worker or in the API, its output for the same input MUST be identical. The report MUST record where it ran, and that location MUST NOT enter any score hash.
16. WHEN an image is built, every producer runtime and its dependencies MUST be pinned by version and lock file or checksum, and recorded with licence in @api/THIRD_PARTY_NOTICES.md.

### Indexing

17. WHEN a revision is indexed, the indexer MUST run every registered chunk producer whose language has inventoried files, not only the primary language's producer.
18. WHEN two producers read the same file, the indexer MUST keep one producer's chunks for it, chosen by tier (`semantic` before `syntax`) and then by kind (`native-process`, `native-in-process`, `tree-sitter`).
19. WHEN the indexer writes a chunk, the payload MUST carry `language`, `producer`, `producer_version` and `tier`.
20. WHEN indexing completes, the index status MUST report per language the files chunked, failed and unsupported, and the producer used.
21. WHEN producers emit call edges, each edge MUST carry the producer as its origin. Symbol lookup and flow tracing MUST prefer `scip`, then `lsp`, then semantic producers, then syntax producers, then runtime edges.

### JavaScript and TypeScript producer

22. WHEN a revision contains JavaScript or TypeScript, the `ts-facts` producer MUST build one TypeScript program from the inventoried `.js`, `.jsx`, `.mjs`, `.cjs`, `.ts` and `.tsx` files and the `<script>` blocks of `.vue` files. It MUST use compiler options from rule 12 over application defaults, and MUST NOT resolve modules from `node_modules`.
23. WHEN `ts-facts` reads a `.vue` file, it MUST report every location in the `.vue` file's own line numbers.
24. WHEN `ts-facts` cannot resolve an imported module or type, it MUST record the import as unresolved and MUST NOT guess a declaration. It MUST count relative and alias imports that name a source file (`local_imports`) apart from package imports and assets.

### Design metrics

25. WHEN a producer supplies design metrics, it MUST emit the `code-metrics-1` field names with the meanings in the deterministic Clean Code specification's Indexing rules 1–2, applied through its metric profile.
26. WHEN a metric profile is published, it MUST list the language's unit kinds, the constructs counted as decision points for `cyclomatic`, the constructs counted for `max_nesting`, the expressions counted as `type_checks`, and which `code-metrics-1` fields the producer supplies.
27. WHEN a chunk carries metrics, it MUST also carry `metric_schema`, `metric_profile` and `metric_fields`.
28. WHEN the metrics stage evaluates a rubric rule for a unit whose `metric_fields` lack a field the rule needs, it MUST skip the rule for that unit and report the rule unavailable for that language, naming the missing field.
29. WHEN the metrics stage needs infrastructure type prefixes, infrastructure type names or unsupported-operation exception types, it MUST take them from `design_vocabulary` records of the unit's language plugin and the detected framework plugins, not from the rubric.
29a. WHEN the localization check reports number formatting that ignores the locale, it MUST match producer call facts against `design_vocabulary` records of kind `locale_blind_call` (`<call kind>:<name>`, such as `function:number_format`), and MUST NOT read code embedded in templates.
30. WHEN the rubric defines thresholds, it MAY override them per metric profile. Overrides MUST be part of the rubric version and content hash.
31. WHEN the Architecture and design stage reports its result, it MUST report unit count, LOC and design metric score per language as well as combined.

### Reachability models

32. WHEN a call-reachability trace is built, its sources and sinks MUST come from `reachability_model` records provided by the language plugin and the detected framework plugins.
33. WHEN a `reachability_model` entry is defined, it MUST name the language, flow type, role (`source` or `sink`), CWE where one applies, and a match on producer facts: a callee symbol identity, a call fact (callee name with receiver kind, receiver type or static class), or a language-defined input such as a superglobal or input stream. It MUST NOT be a regular expression over source text.
34. WHEN a language has call edges but no reachability model for a flow type, the trace coverage for that language and flow type MUST be unavailable, naming the missing model.

### Frontend rule engine

35. WHEN frontend rules run in ESLint, the runner MUST use the pinned ESLint and bundled plugins from the `ts-facts` package, an application-owned flat configuration, no configuration lookup and no inline configuration. The application MUST detect disable comments and count matched findings as suppressed.
36. WHEN a bundled ESLint rule covers an in-house frontend rule, the in-house rule MUST be removed and the ESLint rule mapped to the same category and severity through an application-owned table.
37. WHEN a bundled ESLint plugin is added, its licence MUST permit redistribution in a product offered to others.

### Toolchain data

38. WHEN a check needs a language's build tools, script sources, test runners, quality tools or toolchain version sources (for example Composer scripts, npm scripts, `vendor/bin` tools, PHPUnit), it MUST read them from `toolchain` records of the language plugins.

### Coverage, provenance and comparison

39. WHEN an assessment completes, the report MUST persist, per language and category, every contributing producer and analyzer with name, version, kind, tier and where it ran, and every rule reported unavailable under rule 28.
40. WHEN a category's evidence for a language comes only from syntax-tier producers, the category's confidence reasons MUST say so.
41. WHEN two reports differ in a category's producer set or tiers for any language, the comparison view MUST mark that category's delta non-equivalent and name the difference.

## Constraints & Invariants

- No module under `app/code_quality/` or `app/agent/plugins/` applies regular expressions to source text. Modules that read text evidence are listed with their reason in a test, and any other use of `re` there fails the test.
- Adding a framework means adding a framework plugin. Adding a language means adding a language plugin with a producer. Neither requires editing a category check, the metrics stage or the tracer.
- A missing, failed or partial producer never yields clean coverage. It yields partial or unavailable coverage that names the producer.
- Producer output is deterministic and independent of whether it ran on the worker or in the API.
- The application computes every number. Producers emit facts and metrics only.

## Failure Behavior

1. IF a language's producer is unavailable, THEN categories that depend on it MUST be partial for that language with a reason naming the producer. IF no inventoried language has metric-bearing units, THEN Architecture and design MUST follow the deterministic Clean Code specification's failure rule 1.
2. IF a producer's output fails validation, THEN the service MUST discard it, record the failure with a bounded reason, and continue with other producers.
3. IF a producer reaches a limit, THEN its coverage MUST be partial with the limit named, and records emitted before the limit MAY be used.
4. IF the worker's producer version differs from the API's, THEN the API MUST run the producer locally and record the mismatch.
5. IF an allowlisted compiler setting cannot be read, THEN the producer MUST use application defaults and report the setting as ignored.
6. IF the ESLint runner fails, THEN the in-house frontend rules not yet migrated MUST still run, and migrated rules MUST be reported unavailable rather than clean.

## Conformance

An implementation conforms when:
- every language with a registered producer is indexed with producer provenance;
- PHP facts, metrics and framework records come from the PHP CLI without regular expressions over source text;
- JS/TS chunks, metrics and edges come from `ts-facts`, and Python metrics come from `ast`;
- design rules skip missing fields per language, and vocabulary and reachability models come from plugins;
- frontend rules with ESLint equivalents run in ESLint under the application's configuration;
- producers run with the isolation above, with identical output on the worker and in the API;
- reports persist per-language producer provenance, and comparisons mark producer differences non-equivalent.
