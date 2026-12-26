---
title: "Parse in Each Language's Own Runtime; Python Orchestrates and Decides"
status: accepted
tags:
  - "api"
  - "code-quality"
  - "analyzer-worker"
---

## Context

@.archcore/code-quality/framework-knowledge-lives-in-plugins-over-language-facts.adr.md (accepted 2026-11-16) split framework checks into three layers: language facts from each language's own parser, framework plugins that turn facts into normalized records, and framework-neutral checks. That decision covers framework records only. Metrics, reachability traces, frontend rules, indexing and execution have no matching rule, and the code shows the gaps (checked on `release.1.0`, 2026-12-09):

- **Native already:** the PHP CLI (nikic/php-parser: chunks, `code-metrics-1`, `php-facts-3`), Psalm taint analysis, phpactor through LSP, Semgrep, Betterleaks, SonarQube (remote worker only) and k6. The analyzer worker also ships Node 24.22.1 with scip-typescript and scip-python.
- **Python reads source code with regular expressions:**
  - @api/Python-Service/app/code_quality/flow_tracing.py finds sources and sinks with Laravel- and Symfony-specific PHP regexes.
  - @api/Python-Service/app/agent/plugins/frameworks/laravel/routes.py still parses the route DSL with regexes, next to the facts-based @api/Python-Service/app/agent/plugins/frameworks/laravel/routes_from_facts.py. Its `models.py`, `schema.py` and `wiring.py` do the same.
- **Python reimplements another language's analysis:** @api/Python-Service/app/projects/ui_source/frontend_checks.py checks Angular, React and Vue in-process. Its docstring says it is not a replacement for ESLint or the TypeScript compiler.
- **Single-language indexing:** @api/Python-Service/app/index/indexing_service.py indexes only the primary language, and any PHP wins. A Laravel and Vue revision indexes no TypeScript.
- **Language vocabulary in a neutral file:** @api/Python-Service/app/code_quality/rubrics/clean-code-rubric-2.yml holds PHP namespaces (`illuminate\database\`, `doctrine\dbal\`) and PHP exception names.
- **PHP only:** design metrics come from the PHP CLI alone, so every other language's Architecture and design score falls back to `model-evaluator-legacy`.

Python itself is about 75k lines, against about 4.5k lines of PHP in the CLI. Its orchestration, normalization, retrieval, model requests, scoring and reporting are the parts that need one owner. The question raised on 2026-12-09 was whether each responsibility should move to its own runtime.

## Decision

**Rule: parse in the language's runtime, decide in Python.**

- **Language facts come from producers.** A producer reads one language's source with that language's own parser or compiler, Python's `ast` for Python, or a Tree-sitter grammar. It emits versioned JSON: chunks, facts, design metrics and call edges. References and types still come from the symbol graph (SCIP, LSP, producer edges). No module derives a fact about source code from a regular expression over source text. Configuration, manifests, CI, documentation, lock files and translation catalogs remain data that Python may parse.
- **Python keeps one job:** inventory, analyzer and producer selection, sandboxing, normalization, evidence retrieval, model requests, scoring, coverage, reports and comparison. Producers never score, weight or rank.
- **Each language is a plugin.** A language plugin in `agent/plugins/languages/<name>/` registers its producers and provides language-specific data: design vocabulary, reachability models, toolchain tables and language-only checks such as `strict_types`. Framework plugins provide the framework parts of the same data. Category checks never name a language or a framework.
- **Producers come in tiers.** *Semantic* producers resolve names and types across files: the PHP CLI, and a new Node exporter on the TypeScript compiler API. *Syntax* producers see one file: Python `ast` and the Tree-sitter producer. A design rule that needs a field the producer does not supply is reported unavailable for that language, never passed.
- **Native processes run alike everywhere.** The same pinned producer runs on the project's remote worker when the worker offers it at the same version, otherwise in the API image, so results do not depend on worker configuration. For that reason the API image gains the worker's pinned, checksum-verified Node. Every native producer gets fixed arguments, an app-owned root, empty HOME, no project autoloaders, `node_modules`, plugins or scripts, no runtime downloads, and time, memory and output limits.
- **Frontend rules run in ESLint** with an app-owned configuration and bundled, redistributable plugins, where an equivalent rule exists. The remaining in-house rules stay in Python until replaced.
- **Indexing covers every language with a producer**, not only the primary one.
- **Reports record which producers fed each category.** Comparisons treat a category as non-equivalent when its producer set or tier differs.

Proposed 2026-12-09. Accepted 2026-12-10.

## Alternatives

- **Keep analysis in Python (status quo).** Rejected. Every language and framework gets a second, weaker parser in regexes. Results then differ from the language's own tools, and multi-line or nested syntax is missed (the reason the framework ADR moved routes onto facts).
- **One runtime or service per responsibility.** Rejected. Splitting scoring, retrieval or reporting across runtimes brings no parsing benefit. It would add process boundaries, sandboxes, images and version pins, and let the same finding be weighted in different places. Only parsing gains from the native runtime.
- **Tree-sitter for every language.** Rejected as the only tier. It gives syntax but no name or type resolution, so concrete dependencies, unsupported overrides and resolved call edges stay unavailable. It is kept as the syntax tier.
- **LSP for facts and metrics.** Rejected for this layer, as in the framework ADR. LSP exposes symbols, references and types, not attribute arguments, metrics or framework configuration. It stays a source of graph edges.
- **Node exporter on the remote worker only.** Rejected. The worker is optional per project (@.archcore/code-quality/sonarqube-only-through-remote-worker-joern-removed.adr.md). Assessing the same revision with and without a worker would then give different Architecture and design scores. Psalm already follows the worker-or-API pattern.
- **Rewrite the orchestrator in another language.** Rejected. Orchestration is not where accuracy is lost, and the rewrite cost is large.

## Consequences

- New: a producer contract and output validator, a shared native-process runner (Semgrep's sandbox, generalized), producer capabilities on the worker, and a `ts-facts` Node package in the API and worker images. The API image grows by a pinned Node runtime and the exporter's locked dependencies, listed in @api/THIRD_PARTY_NOTICES.md.
- Retired, step by step: the Laravel regex route parser, the regex sources and sinks in `flow_tracing.py`, PHP vocabulary in the rubric, frontend rules with an ESLint equivalent, and the primary-language-only indexing branch.
- PHP framework facts need a richer export (call sites with receiver kind), so `php-facts-3` becomes `php-facts-4`.
- Architecture and design gets a real metric path for JS/TS (semantic) and Python (syntax). Go, Java, C#, Ruby and Rust can get syntax-tier metrics from the existing Tree-sitter walker.
- Reports from before the change are non-equivalent with later reports in categories whose producers changed.
- Adding a language means a language plugin and a producer. Adding a framework still means one plugin. Neither changes a check.
- Specified in @.archcore/code-quality/language-fact-producers.spec.md; sequenced in @.archcore/code-quality/implement-language-fact-producers.plan.md.
