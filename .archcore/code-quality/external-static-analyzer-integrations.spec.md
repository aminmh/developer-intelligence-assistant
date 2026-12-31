---
title: "External Static Analyzer Integrations"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Purpose & Scope

Defines optional SonarQube, SCIP, LSP indexer, and Rector analyzer integrations for Code Quality assessments and the symbol graph. Integrations enrich revision-scoped evidence; they do not independently assign category scores or prove that a codebase is defect-free. SonarQube findings may depend on server edition, analyzer version, language, and analysis mode. This specification does not imply that every integration is currently implemented. Joern was removed, and its clauses (14-16, 31 and failure clause 4) are withdrawn: @.archcore/code-quality/sonarqube-only-through-remote-worker-joern-removed.adr.md.

## Surface

- Analyzer registration, orchestration, normalization, and assessment provenance: @api/Python-Service/app/code_quality/.
- Project-scoped integration settings and authenticated Web proxy: @api/Python-Service/app/routers/project_settings.py (settings and worker checks), @api/Python-Service/app/code_quality/http.py (SonarQube) and @web/src/server/codeQualityRoutes.ts.
- Coverage and finding provenance in reports: @web/src/components/CodeQualityView.vue.
- SonarQube and analyzer-worker setup, and the developer's list of open SonarQube findings: the Check-ins view, @web/src/components/checkins/SonarQubePanel.vue and @web/src/components/checkins/ExternalAnalyzerSetup.vue. The setup moved there from a Code quality tab (2026-12-18) so SonarQube sits next to the Sentry issues Check-ins already shows (@.archcore/check-in-calendar/sentry-backlog-goes-to-the-improvement-plan-not-the-calendar.adr.md); the settings API under `/code-quality/projects/{id}/external-analyzers` is unchanged because assessments still read it.
- Existing assessment and analyzer contracts: @.archcore/code-quality/codebase-quality-assessment.spec.md and @.archcore/code-quality/expand-static-analyzer-coverage.plan.md.

## Normative Behavior

1. WHEN an administrator enables an integration, the settings service MUST scope its configuration to an authorized project.
2. WHEN an analyzer is registered, the registry MUST identify its name, version, supported languages, evidence types, categories, and execution limits.
3. WHEN an assessment selects an external analyzer, the orchestrator MUST require an explicit project-level enablement.
4. WHEN an external analyzer produces results, the normalizer MUST retain finding identity, category, severity, language, path, line range, and tool provenance.
5. WHEN an analyzer reports coverage, the report store MUST retain scanned files, unsupported files, skipped files, and completion status.
6. WHEN an analyzer emits findings, the assessment service MUST provide bounded normalized evidence to the existing evaluator.
7. WHEN the evaluator receives analyzer evidence, it MUST cite supplied evidence identifiers and apply the existing assessment rubric.
8. WHEN an analyzer produces no findings, the evaluator MUST NOT treat that result alone as proof that a category has no defects.
9. WHEN an analyzer is unavailable or fails, the assessment service MUST preserve other analyzer results and report the affected coverage as partial or unavailable.
10. WHEN a SonarQube integration is configured, the settings service MUST record server identity, edition when available, scanner version, and enabled language capabilities.
11. WHEN SonarQube analysis requires project source transmission, the setup view MUST disclose the destination and require explicit user consent before upload.
12. WHEN a SonarQube token is configured, the credential manager MUST store it in the OS credential store.
24. WHEN a SonarQube token is used, each service MUST omit it from reports, logs, and model context.
13. WHEN a SonarQube server is contacted, the connector MUST use the configured server and enforce the approved network and timeout limits.
17. WHEN an assessment completes, the report store MUST snapshot enabled integrations, versions, capabilities, and outcomes.
18. WHEN saved reports use different analyzer integrations or capabilities, the comparison view MUST mark their scores non-equivalent.
19. WHEN an integration is disabled or unavailable, the assessment service MUST continue with other eligible analyzers.
20. WHEN an integration configuration changes, the settings service MUST validate it before replacing the saved configuration.
21. WHEN a user tests SonarQube access, the connector MUST use the saved OS credential to query project analysis and issue APIs.
22. WHEN a SonarQube access check runs, the connector MUST NOT upload source or start an assessment.
23. WHEN the SonarQube access check succeeds, the setup view MUST state that project-result read access was verified and analysis-write permission was not tested.
25. WHEN a SCIP indexer runs, the worker MUST index only the immutable assessed revision without running project builds, dependency installs, or package scripts.
26. WHEN SCIP output is loaded, the graph loader MUST bound occurrences per revision and store definitions and references as symbol-graph edges with origin `scip`.
27. WHEN SCIP and parser edges describe the same reference, symbol lookup and flow tracing MUST prefer the `scip` edge.
27a. WHEN no `scip` edge exists for a reference, symbol lookup and flow tracing MUST use the parser edge.
28. WHEN a language has no supported SCIP indexer or indexing fails, the registry MUST report SCIP coverage for that language as unavailable with a reason.
29. WHEN Rector runs, the worker MUST use dry-run mode on the assessed source without the project's autoloader or dependencies.
29a. WHEN Rector runs, the worker MUST NOT change any file.
30. WHEN Rector reports a change, the normalizer MUST record the rule, path, and line range as an upgrade finding, without applying the diff.
31. WHEN a revision becomes ready, the index worker MUST run its SCIP and LSP indexers in the background `references` stage, not before (@.archcore/knowledge-base/staged-indexing.spec.md).
31a. WHEN an index job arrives during an LSP run in the API process, the driver MUST end the run and return what it found.
31b. WHEN a stopped LSP run continues, the driver MUST count the time of the revision's earlier runs against `run_timeout`.
31c. WHEN a run stops before it looked up every use site of a changed file, the driver MUST leave that file out of the stored export's file list.
32. WHEN an LSP indexer runs, the driver MUST start the language server on one immutable revision's extracted source.
32a. WHEN a project has a consented analyzer worker, the references stage MUST run the LSP indexer on that worker.
32b. WHEN a project has no consented analyzer worker, the references stage MUST run the LSP indexer in the API process.
32c. WHEN the LSP indexer is unavailable or fails, the references stage MUST keep the parser's references in the symbol graph.
33. WHEN an LSP indexer starts a language server, the adapter MUST disable project builds, build scripts, procedural macros, editor plugins, and dependency downloads.
33a. WHEN an LSP indexer starts a language server, the driver MUST give it empty home and configuration directories.
34. WHEN an LSP indexer collects symbols, the driver MUST discard locations outside the revision.
34b. WHEN a reference's source text names another symbol, the driver MUST discard that reference.
34a. WHEN a language server lacks call hierarchy, the driver MUST derive call edges from each reference's enclosing definition.
34b. WHEN a method call, static call, function call or `new` lies outside every function and method, its caller MUST be the file, as symbol `file:<path>` of kind `file`. Imports, class names and constants there stay out of the graph.
35. WHEN LSP output is loaded, the graph loader MUST bound requests and occurrences per revision and store edges with origin `lsp`.
36. WHEN `scip`, `lsp`, and parser edges describe the same reference, symbol lookup MUST prefer `scip`, then `lsp`, then the parser edge.
37. WHEN an LSP indexer reaches its request, time, or output limit, the registry MUST report that language's LSP coverage as partial.
37a. WHEN a `references` request exceeds the short timeout, the driver MUST retry that definition after all others with the long timeout. While retries wait, the first pass MUST stop at a reserve before the run deadline: `retry_share` of the references time, at most one long timeout per waiting definition per server. Reserve time the retries do not use MUST go back to the definitions not yet asked.
37b. WHEN the host's server count is above one, the driver MUST run that many language-server processes over one shared definition queue.
37h. IF a language's first server is missing, does not start or stops answering, THEN the registry MUST run the language's own server.
37i. WHEN the registry starts a first server, the launcher MUST refuse it network sockets.
37c. WHEN an LSP run ends, the references stage MUST store its export with each definition's query state, keyed by the source archive checksum.
37d. WHEN a previous revision of the project has a stored export, the driver MUST keep its references whose source file is unchanged and whose target is still defined, unless this run answered for that target.
37e. WHEN files changed since that revision, the driver MUST look up the definition of every identifier in a changed file that spells a project definition, record each answer as a reference from that file, and query `references` first for the definitions no earlier run answered. WHEN the server lacks go-to-definition, the driver MUST instead query every definition whose name appears in a changed file.
37f. WHEN run time remains after the changed set, the driver MUST query definitions that no earlier run queried, those that timed out in an earlier run last.
37g. WHEN an export builds on a previous one, the registry MUST report coverage complete only when every definition is queried or reused.
38. WHEN a user opens the Setup tab of Check-ins, the SonarQube panel MUST offer the setup of clauses 10 to 12 and 20 to 23, and the Code quality view MUST NOT offer it.
39. WHEN a link names the former Code quality tab (`?tab=code-quality&panel=external`), the web app MUST open the Setup tab of Check-ins, which holds the Sentry and SonarQube panels (`?tab=check-ins&panel=setup`).
40. WHEN the SonarQube panel lists findings, the connector MUST read only open issues of the saved project through the analyzer worker with the saved credential, worst severity first, bounded to 200 issues per read, and MUST NOT upload source, start an assessment or store the findings. The panel states the total and whether the list was cut. [assumption: Check-ins plans only Sentry; SonarQube findings are listed per project, not matched to a developer or turned into check-ins.]

## Constraints & Invariants

- SonarQube, SCIP, and Rector are optional evidence providers and do not replace the existing analyzer registry, Semgrep baseline, or evaluator.
- The analyzer worker's networks block outbound access except to SonarQube (@.archcore/code-quality/remote-analyzer-worker.spec.md, clause 26). The API container does not block it, so for LSP runs in the API process isolation rests on clause 33: every server feature that runs project code, loads dependencies, or downloads is off.
- LSP indexing is configured per language in @api/Python-Service/app/config/lsps.yml; PHP is the first language (@.archcore/agent-tools/language-servers-feed-the-symbol-graph-at-index-time.adr.md), with phrost and phpactor as its backup (@.archcore/agent-tools/phrost-finds-php-references-and-phpactor-is-the-backup.adr.md).
- LSP speed (@.archcore/agent-tools/lsp-indexing-reuses-unchanged-files-and-runs-servers-in-parallel.adr.md): `references` short timeout 3 s, long timeout 15 s [assumption]; server count per host from `LSP_INDEX_PHP_SERVERS`: `auto` in the API container (1 at its default 1,536 MiB limit, up to 3 when `PYTHON_API_MEM_LIMIT` is higher) and 3 on the analyzer worker. Stored exports are removed with the repo map when no other revision shares the archive (@.archcore/code-quality/revision-removal.spec.md clause 7).
- SCIP indexing covers TypeScript/JavaScript and Python only; Java and PHP indexers need project builds or dependency installs and are out of scope (2026-11-11).
- Tool support is declared per installed version and capability; the system does not infer universal language coverage.
- The assessed source remains tied to one immutable project revision and effective exclusions.
- Analyzer execution remains bounded, read-only, and separate from project builds, tests, and user-defined commands.
- SonarQube source transfer requires explicit opt-in; only the configured server may receive source or analysis data.
- Provider output is untrusted input and is size-limited, schema-validated, and normalized before entering reports or model context.
- Existing reports remain readable when these integrations are absent.

## Failure Behavior

1. IF a SonarQube server is unreachable or rejects credentials, THEN the connector MUST report an actionable integration failure without exposing secrets.
2. IF a SonarQube edition or analyzer lacks a detected language, THEN the report MUST identify that language as unsupported by the integration.
3. IF a provider returns malformed, oversized, or out-of-revision results, THEN the normalizer MUST reject them and record a bounded failure.
5. IF an integration exceeds its time, memory, or output limit, THEN the runner MUST stop that integration and preserve other analyzer outcomes.
6. IF credentials are missing or invalid, THEN the integration MUST stop before transmitting source or analysis requests.
7. IF a SonarQube access check is denied, THEN the setup view MUST explain the required project-result read permission separately from Execute Analysis permission.
8. IF a language server is missing, crashes, or needs a disabled feature, THEN the registry MUST report that language's LSP coverage unavailable with a reason.

## Conformance

A conforming implementation offers explicit project-scoped optional integrations, reports versioned language capabilities and coverage, normalizes bounded revision-scoped findings, protects credentials and source transmission, provides a source-free SonarQube read-access check, and preserves existing assessment behavior when integrations are disabled or unavailable.