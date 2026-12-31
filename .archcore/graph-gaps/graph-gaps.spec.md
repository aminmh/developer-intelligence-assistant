---
title: "Code Graph Gaps: Fix the Known Ones, Report Them per Project, Find New Ones with Graphify"
status: draft
tags:
  - "agent-tools"
  - "api"
  - "frontend"
---

## Purpose & Scope

A gap is a connection that exists in the source and is missing from DIA's code graph. A gap used to be silent: impact, chat and endpoint lookups simply returned less. This spec has three parts:

- **A. Known gaps:** the ones found on 2026-12-31 by comparing DIA with Graphify 0.9.139 on nine public projects.
- **B. Gap report:** numbers and warnings that DIA stores for every indexed revision, in any language, without Graphify.
- **C. Comparison command:** a maintainer's tool that runs DIA and Graphify on one folder and lists what DIA lacks.

**Decision.** Graphify is a test tool for DIA's maintainers. It is never a dependency of the product, never runs on a user's install, and its edges never enter DIA's graph. Rationale: it infers receivers from syntax and can be wrong (on koel, 56 of its front-end calls go from production code to mocks or test files), while DIA's PHP graph found every call Graphify found in `app/` and 490 more. Confirmed by the user on 2026-12-31.

Excluded: new parsers or language servers for Python, Java, C#, Ruby, Go and Rust (each gets its own spec, chosen with part C's results; Python's is @.archcore/graph-gaps/python-calls-between-files.spec.md); docs, PDFs and images in the graph; community detection; AI resolution of calls.

## Surface

**A**
- @api/Python-Service/php/src/Console/CodeParseRenderer.php: JSON output of `code-parse`.
- @api/Python-Service/node/ts-facts/src/inventory.mjs (`projectOptions`, `NearestOptions`) and @api/Python-Service/node/ts-facts/src/cli.mjs (`local_imports`, `config.files`).
- @api/Python-Service/app/projects/ui_source/ui_map.py: `_Resolver`.
- @api/Python-Service/app/agent/plugins/frameworks/laravel/routes_from_facts.py: `provide_routes`.
- @api/Python-Service/app/projects/frontend/handlers.py: `assumed_prefix`, `match_handlers`.
- @api/Python-Service/app/lsp/file_symbols.py, @api/Python-Service/app/lsp/indexer.py, @api/Python-Service/app/inspection/service.py: files as callers.
- `LSP_INDEX_PHP_MAX_REFERENCES` in @api/.env.example.

**B**
- @api/Python-Service/app/index/graph_gaps.py: counts, warnings and storage per source archive, beside the repository map.
- `graph_gaps` on each revision of the project scope, `coverage_reasons` of an impact report, and `GET /code-quality/projects/{project}/revisions/{revision}/graph-gaps`.

**C**
- @scripts/graph-gaps.py: `just graph-gaps <folder>`, `--samples` and `--verdict`.
- @scripts/graph-gaps.Dockerfile: Graphify's own image, built on a maintainer's computer.
- @scripts/graph-gaps.samples.json: pinned public projects with their accepted calls.
- @scripts/graph-gaps.review.json: a person's verdicts on calls of those projects.

**Gap report of one language**

| Field | Meaning |
|---|---|
| `files`, `files_read` | Source files of the language, and those that produced symbols |
| `source` | The producer the call counts come from |
| `calls_resolved` | Calls linked to a definition in the project, once per caller and target |
| `calls_unresolved` | Calls the producer saw and could not link; `null` when it does not count them |
| `cross_file_share` | Share of `calls_resolved` whose two ends are in different files |
| `imports`, `imports_unresolved` | Relative or alias imports of source files, and those that found no file. Packages and assets are not counted |
| `routes_assumed` | Route files read under clause 6 |
| `references`, `max_references` | References of the language server, and its limit |
| `limits` | Limits reached, by name |
| `warnings` | Codes from clause 14 |

## Normative Behavior

### A. Known gaps

1. WHEN a PHP chunk holds bytes that are not valid UTF-8, `code-parse` MUST replace those bytes and emit every chunk of the run. Rationale: one string such as `"\xa3"` in a test made the whole PHP parse fail, and a Git snapshot of that project could not be indexed.
2. WHEN `code-parse` replaces bytes, it MUST NOT report the file as malformed.
3. WHEN `ts-facts` resolves an import, it MUST use the `tsconfig.json`, else `jsconfig.json`, of the importing file's folder, else of the nearest folder above it inside the revision. A config without `baseUrl` and `paths` gives way to the first of its `references` that has them.
4. WHEN the UI map resolves an import, it MUST choose the config as in clause 3, and fall back to the configs of the application's root, then to `@/` as `src/`.
5. WHEN `ts-facts` reports its configuration, it MUST list every config it used, and count imports that name a source file of the project apart from package imports and assets.
6. WHEN a loader names a Laravel route file by a path built at run time, the route reader MUST read every file under `routes/` that no other loader reaches, with only the attributes written in that file, and mark its routes `load: assumed`. Every other route is `load: traced`. WHERE every loader can be followed, a file that none reaches is dead code and MUST give no routes.
7. IF an assumed route has the same method and path as a traced one, THEN the route reader MUST keep the traced one.
7a. IF an assumed route has no authorization guard, THEN the route authorization check MUST count it as `unknown` and emit no finding. Rationale: middleware may be added where the file is loaded.
8. WHEN a request path matches no route, the matcher MUST try the first one or two fixed segments of the routes as a prefix, and use the one prefix that gives the most of that front end's unmatched requests a route, provided it is at least half of them [assumption: half]. Some fixed text after the prefix MUST match too.
9. WHEN a request matches through such a prefix or an assumed route, the matcher MUST mark the result `possible` and name the reason (`assumed_prefix` or `assumed_route_file`).
10. WHEN a method call, static call, function call or `new` lies outside every function and method, the indexer MUST store it with the file as its caller, as symbol `file:<path>` of kind `file`. Imports, class names and constants outside functions stay out of the graph. A file that calls nothing of the project is no symbol.
10a. Flow tracing, dependency differences and symbol lists MUST NOT use `file` symbols. Rationale: a revision indexed before clause 10 has none, so a difference would show changes that nobody made.
11. WHEN the impact walk reaches a `file:` symbol, it MUST report the file with the line of the call and stop there.
12. WHEN a language-server run starts, it MUST take `max_references` from `LSP_INDEX_PHP_MAX_REFERENCES`, default 100,000.

### B. Gap report

13. WHEN an indexing run or its references stage ends, the indexer MUST store the gap report of every language in the revision. The references stage replaces the parser's call counts; a language it could not read keeps them.
14. WHEN the gap report is stored, it MUST carry these warnings:

    | Code | Condition |
    |---|---|
    | `language_not_read` | files exist, `files_read` is 0, and the producer did not finish or does not exist |
    | `few_cross_file_calls` | `files_read` is at least 20 and `cross_file_share` is below 10%, or no call was resolved |
    | `imports_unresolved` | more than 10% of `imports` found no file |
    | `routes_assumed` | at least one route file was read under clause 6 |
    | `limit_reached` | `limits` is not empty |
    | `limit_near` | references are above 80% of `max_references` |

15. WHEN the Knowledge Base shows a revision, it MUST show each language's warnings in plain words, with what the user can miss because of them.
16. WHEN an impact report covers a language with `language_not_read`, `few_cross_file_calls`, `imports_unresolved` or `limit_reached`, the impact service MUST add `graph_gap:<language>:<code>` to `coverage_reasons` and report coverage `partial`. `routes_assumed` and `limit_near` do not lower coverage: no caller is missing because of them.
17. WHEN a revision has runtime calls, the gap report's route MUST list the caller and callee pairs seen on that revision that have no static edge, at most 100, most calls first, under `runtime_leads`. A pair whose caller has an edge to a method of the same name is left out: the static edge names the parent class or interface.
18. WHERE runtime leads are shown, they MUST be named leads, not errors. Rationale: a framework calls handlers, listeners and middleware itself, and an uninstrumented method between two spans is not recorded.

### C. Comparison command

19. WHEN `just graph-gaps <folder>` runs, it MUST index a copy of the project's own files with this checkout's producers in the API image, and with language servers where one is configured.
20. WHEN it runs Graphify, it MUST use the pinned version, on the same copy, in a container without a network and without any key, and only its code extraction.
21. WHEN both have run, the command MUST compare calls as (caller file, callee file, callee name): a constructor counts as its class, and namespaces are dropped from names. JavaScript, TypeScript and Vue are one language here.
22. WHEN it compares, the command MUST sort each call into `both`, `dia_only` or `graphify_only`, per language, with cross-file counts.
23. WHEN a call of Graphify goes from production code to a test or mock file, the command MUST count it under `graphify_suspect` and leave it out of the other counts.
24. WHEN it reports `graphify_only` calls, the command MUST group them by shape (constructor, call on a typed variable or property, imported function, bare call in the same file, callback passed by name, call outside a function, other), and show at most 20 per group with file, line and source text.
25. WHEN a person reviews a call, their verdict MUST be one of `dia_gap`, `graphify_wrong` or `by_design`, stored with the project, commit and call. A reviewed call is not shown again. A verdict on a project that is not a public sample MUST stay outside the repository.
26. WHEN the report gives a share, it MUST call it "of Graphify's calls that DIA has", never accuracy or recall.
27. WHEN a `dia_gap` is fixed, a fixture test MUST reproduce it without Graphify.
28. WHEN `just graph-gaps --samples` runs, it MUST compare every sample with its accepted calls and fail when DIA lacks a call that both tools had, naming it. A change in `dia_only` is not checked.

## Constraints & Invariants

- A gap is never filled by a guess that looks certain: assumed routes and prefixes are always marked.
- Parsing stays rule-based. No model decides where files are, what an alias means or what a call reaches.
- The product image contains neither Graphify nor its output. No test in CI needs it.
- Part B reads what the index already holds and parses nothing again. Measured: 1.4 s for 1,777 PHP files.
- The comparison sends nothing over the network after its downloads, so it can run on a private project.
- When output of a producer changes, its version is raised (`PHP_CLI_VERSION`, `TS_FACTS_VERSION`, `EXTRACTOR_VERSION`, `ROUTES_VERSION`, and `EXPORT_VERSION` of stored language-server answers).
- Agreement between both tools is not proof, and no warning is not proof of a complete graph. Calls that neither tool finds are invisible to part C; runtime leads (clause 17) are the only check on them.

## Failure Behavior

- F1. IF the nearest config cannot be parsed, THEN the resolver MUST try the next one and name the file it passed over.
- F2. IF two prefixes in clause 8 match equally many requests, THEN the matcher MUST use neither.
- F3. IF a count in the gap report is not available from a producer, THEN it MUST be `null`, never 0.
- F4. IF Graphify's image cannot be built, fails or has another version than the pinned one, THEN the command MUST stop before comparing and say how to repair it.
- F5. IF DIA's producers fail for a language, THEN the command MUST report `language_not_read` first and still compare the other languages.
- F6. IF the report cannot be counted or stored, THEN the index MUST still succeed. A revision without a report has no warnings and no reasons from clause 16.

## Conformance

- Given koel at f832b95, When it is indexed, Then PHP reads 1,785 files (0 before), 399 resolved front-end calls cross files (47 before), and 233 routes are found (2 before).
- Given koel's front end, When its requests are matched, Then 33 have an address (0 before) and each has a possible handler; `DELETE lastfm/disconnect` gives `DELETE /api/lastfm/disconnect` with `assumed_prefix`.
- Given BookStack, monica and firefly-iii, whose loaders can all be followed, When routes are read, Then nothing changes and no route is assumed.
- Given koel, When it is indexed through the real pipeline with Neo4j and Qdrant in a container of 1,536 MiB, Then it is ready (34 s), its references are complete (56 s), and the impact of `EmbedController::getPayload` names `routes/api.base.php`. Checked on 2026-12-31.
- Given Flask at 49943b5, When it was indexed before calls between Python files were followed, Then Python carried `few_cross_file_calls`; now it carries no warning.

Check map (`python -m pytest app/tests/<file>` in the API image unless noted):

- 1-2: test_php_cli.py::test_code_parse_replaces_invalid_utf8
- 3, 5, F1: `node --test test/*.test.mjs` in @api/Python-Service/node/ts-facts/
- 4, F1: test_frontend_ui_map.py::test_ui_map_uses_nearest_config
- 6-7a: test_laravel_routes.py, test_laravel_route_authorization.py
- 8-9, F2: test_frontend_handlers.py
- 10-12: test_lsp_indexer.py, test_inspection.py, test_change_impact.py::test_impact_stops_at_file, test_neo4j_integration.py
- 13-14, 18, F3, F6: test_graph_gaps.py
- 15: `npx tsx --test tests/graphGaps.test.ts` in @web/
- 16: test_impact_route.py::test_impact_names_graph_gaps
- 17: test_neo4j_integration.py::test_runtime_leads_are_calls_without_a_static_edge
- 19-28, F4-F5: `python3 -m unittest scripts/tests/test_graph_gaps.py`, and `just graph-gaps --samples` before a release

## Clarifications

- 2026-12-31: the limits of `few_cross_file_calls` were checked on nine projects. With the parsers alone they flag Flask (0%); spring-petclinic is just above (11%), and every other one is at 20% or more. C# and Ruby pass although DIA has under half of Graphify's calls there.
- 2026-12-31: most calls that DIA lacks on koel's front end (618 of 975) lie outside functions, mainly in test files, and are not in its graph: clause 10 covers the language server, the PHP parser and the Python parser only.
- Open: a loader in a class outside `app/Providers/` and `bootstrap/` is not read, so its route files are still missing without a warning.
- Open: whether `file` symbols should also exist for JavaScript and TypeScript.
