---
title: "Port Import-Aware Recognizers to the Tree-sitter UI Map"
status: draft
tags:
  - "api"
  - "frontend"
---

## Goal

Implement the UI map JS/TS facts spec in the in-process Tree-sitter extractor (@api/Python-Service/app/projects/frontend/ui_map.py, @api/Python-Service/app/projects/frontend/parsing.py): record import bindings and module constants, resolve constants across files, follow tsconfig `extends` and `references`, recognize HTTP clients and stores by import origin with a flagged name fallback, and measure the result on the four samples of the Oxc facts spike.

The spike's `facts.mjs` (@api/analyzer-worker/oxc_spike/facts.mjs on branch `spike/oxc-facts`, commit 8ac0dac) is the reference for the recognizer logic; none of its code is copied, because it walks ESTree nodes and this plan walks Tree-sitter nodes.

## Tasks

### Phase 1: Facts — bindings, constants, resolver, URL suffixes

1. [x] T1 Record import bindings and module-level constants for every scanned file, including broken files

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/projects/frontend/parsing.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: ui-map-js-ts-facts#1-2, ui-map-js-ts-facts#F3
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k "records_import_bindings or records_module_constants or keeps_facts_from_broken_files"` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k "records_import_bindings or records_module_constants or keeps_facts_from_broken_files"` @ fa596d8

2. [x] T2 Resolve URL, route path and route child constants across files within six hops

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: ui-map-js-ts-facts#3, ui-map-js-ts-facts#F2
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k "follows_constants_across_files or stops_on_cycle"` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k "follows_constants_across_files or stops_on_cycle"` @ d2b04c6

3. [x] T3 Follow tsconfig extends and references in _Resolver, continuing past missing files

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: ui-map-js-ts-facts#12, ui-map-js-ts-facts#F1
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k "tsconfig_extends_and_references or missing_tsconfig_reference"` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k "tsconfig_extends_and_references or missing_tsconfig_reference"` @ d2b04c6

4. [x] T4 Drop a conditional with an empty-string branch from built URL templates

   - files: @api/Python-Service/app/projects/frontend/parsing.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: ui-map-js-ts-facts#11
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k optional_url_suffix` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k optional_url_suffix` @ d2b04c6

### Phase 2: Recognizers by import origin

5. [x] T5 Report HttpClient and axios, ky or ofetch calls traced by import with origin import

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: ui-map-js-ts-facts#4-5, ui-map-js-ts-facts#13
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k "angular_http_client_by_import or axios_instance_by_import or output_keeps_fields"` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k "angular_http_client_by_import or axios_instance_by_import or output_keeps_fields"` @ 6c9bb64

6. [x] T6 Report object-configured request calls with method and path or url keys as origin shape

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: ui-map-js-ts-facts#6
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k request_config_call_is_http` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k request_config_call_is_http` @ 6c9bb64

7. [x] T7 Limit the name fallback to untraceable receivers, flagged origin name, keeping unbuilt URLs

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: ui-map-js-ts-facts#7-8, ui-map-js-ts-facts#F4
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k "name_fallback_is_flagged or ignores_non_client_package_receivers or reports_unbuilt_urls_as_none"` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k "name_fallback_is_flagged or ignores_non_client_package_receivers or reports_unbuilt_urls_as_none"` @ 6c9bb64

8. [x] T8 Recognize stores by import origin, including QueryClient, with a flagged name fallback

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: ui-map-js-ts-facts#9-10, ui-map-js-ts-facts#15
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k "stores_by_import_origin or query_client_is_store or store_name_fallback_is_flagged"` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k "stores_by_import_origin or query_client_is_store or store_name_fallback_is_flagged"` @ 6c9bb64

9. [x] T9 Raise EXTRACTOR_VERSION to 10 for the changed recognition rules

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: ui-map-js-ts-facts#14
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k extractor_version_increased` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_ui_map.py -k extractor_version_increased` @ 6c9bb64

### Phase 3: Benchmark on the spike samples

10. [x] T10 Bring the four pinned samples, gold sets and scorer into the tests

   - files: @api/Python-Service/app/tests/fixtures/frontend_samples/ @api/Python-Service/app/projects/frontend/benchmark.py @api/Python-Service/app/tests/test_frontend_benchmark.py
   - covers: none
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_benchmark.py -k "scoring or samples_are_pinned"` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_benchmark.py -k "scoring or samples_are_pinned"` @ f80a544

11. [x] T11 Hold the UI map's recall and precision on the samples in tests

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_benchmark.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: none
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_benchmark.py tests/test_frontend_ui_map.py -k "ui_map_scores or relative_url_on_traced_client or index_route_takes_parent_path"` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_frontend_benchmark.py tests/test_frontend_ui_map.py -k "ui_map_scores or relative_url_on_traced_client or index_route_takes_parent_path"` @ f80a544

Task notes:

- Work happens on branch `feature/ui-map-import-origin` (api repo, worktree `api/.claude/worktrees/ui-map-import-origin`), cut from `release.1.0` at ae1670f. Checks run from `api/`; in a worktree add `-p api` so compose reuses the built `api-python-api` image (the default project name in the main checkout).
- T1 keeps bindings per file in `_File` beside `imports`; a broken file keeps the bindings and constants Tree-sitter recovered (spike: Tree-sitter kept 10% of AST facts from truncated Angular files, Oxc 0%).
- T2 makes each file's `constants` a `_Scope` that falls back to a project-wide `_Values` resolver (module constants, imports, `import * as`, barrels, object members such as `articlePaths.delete`), so `_build_address` in @api/Python-Service/app/projects/frontend/parsing.py resolves across files unchanged; route arrays may hold route objects imported from other files, which resolve their modules from the declaring file (`defined_in`).
- Phase 1 commits: fa596d8 (T1), d2b04c6 (T2–T4; one commit per phase from here, at the user's request). Full suite at d2b04c6: 49 failed, 2196 passed, 1 collection error, the same 50 failures as the base ae1670f (2188 passed), all PHP-tool and environment tests.
- Phase 2 keeps the current output shape and adds `origin` to every HTTP call and store; `_HTTP_CLIENT` and `_STORE_CALLS` stay as the flagged fallback. ngrx `createFeature`/`createReducer` (already recognized by name) are traced by import too. Commit 6c9bb64; full suite 49 failed, 2207 passed, same failures as the base.
- Phase 3 results at f80a544 (recall / precision, %): HTTP calls plus components 100 / 98.9 across the four samples (spike Tree-sitter baseline 86 / 95); Angular HTTP 100 / 100 (94 / 94); Vue HTTP 100 / 95 (0 / 0); held-out HTTP 100 / 100 (68 / 68); React routes 100 / 86 (0 / 0); stores 100 on every sample. Local imports resolved: 99, 76, 100, 99. Remaining gaps: the held-out sample's JSX `<Route>` routes through wrapper components (0 / 0, unchanged), route containers and catch-alls listed beside their pages (Angular route precision 77), and wrapper `fetch` calls with no visible URL reported as `url: None` (one each in React and Vue). Full suite 49 failed, 2219 passed, same failures as the base.
- Published 2026-12-04 as PR #47 (https://github.com/aminmh/developer-intelligence-assistant/pull/47) into `release.1.1.1`: the four local commits rebuilt under `api/` with `git am --directory=api` as af23268 (T1), 4a73613 (Phase 1), 721fd20 (Phase 2), 8ad7d14 (Phase 3), plus c35dd54 (README UI map bullet). On that branch: 59 front-end tests pass; full suite 49 failed, 2225 passed, the same failures as `release.1.1.1` at 54cf321 (2194 passed). The proof SHAs above are the local `api` repo commits on `feature/ui-map-import-origin`.
- Two behaviors found while measuring are not spec clauses yet: a traced client's path without a leading slash (axios `defaults.baseURL`) is read as `/path`, and a React Router `{ index: true }` route renders at its parent's path. Each has a test in @api/Python-Service/app/tests/test_frontend_ui_map.py.
- T3 starts from the four config names `_Resolver` reads today and adds the `extends` chain and `references`; the Vue spike sample references a `playwright/tsconfig.json`, and a missing one must not stop resolution.
- T4 changes `'/articles' + (feed ? '/feed' : '')` from `/articles{feed}` to `/articles`.
- Phase 3 brings the four pinned samples and gold sets from `spike/oxc-facts` (`tests/fixtures/oxc_spike/`, MIT-licensed sources) into the test fixtures and scores the UI map with the spike scorer (@api/Python-Service/app/spike_oxc/score.py on that branch).
- Spike samples, pinned: Angular `gothinkster/angular-realworld-example-app` a7a19c5; React `yurisldk/realworld-react-fsd` 969709a; Vue `mutoe/vue3-realworld-example-app` 741c215; held-out React `angelguzmaning/ts-redux-react-realworld-example-app` cb39756. Gold sizes (HTTP calls, components, routes, stores): Angular 18/18/10/6, React 0/50/19/2, Vue 19/22/11/1, held-out 19/42/8/10. React has no labelled HTTP calls: its Orval client is generated at build time and not committed.
- Gold-set labelling rules: an HTTP call is labelled where an endpoint URL is visible at the call, at the callee line, with parameters written `{}` and no origin, base variable, query string or trailing slash; a wrapper that receives the URL as a parameter is not labelled, its concrete call sites are. Components: `@Component` classes, module-level PascalCase functions or classes returning JSX, and every `.vue` file (line 1). Routes: full joined paths, catch-alls and pure redirects skipped, a container without its own view not listed, the component file when statically resolvable. Stores: Angular `@Injectable` classes, Pinia, Redux, zustand, `createContext` and `QueryClient` declarations. Matching: HTTP calls by method, URL template, file and line ±2; components and stores by name and file; routes by path, plus file when the gold names one.

## Acceptance Criteria

- Every check in the spec's check map passes in @api/Python-Service/app/tests/test_frontend_ui_map.py.
- `docker compose run --rm --no-deps python-api python -m pytest tests/test_contract_conformance.py` passes, so the conformance checker still reads the UI map output.
- On the spike samples, recall on HTTP calls plus components reaches at least 98% and React route recall at least 95%, with precision no lower than the spike baseline (95%) [expected].

## Dependencies

- `tree-sitter-language-pack` 1.22.1 with the `typescript`, `tsx` and `vue` grammars (@api/Python-Service/requirements.txt, @api/Python-Service/Dockerfile).
- The spike branch `spike/oxc-facts` stays readable until Phase 3 copies its fixtures.

## Declared Delta

- create adr `tree-sitter-stays-the-js-ts-facts-parser` — the decision this plan implements
- create spec `ui-map-js-ts-facts` — the contract this plan implements
- create plan `port-import-aware-recognizers-to-the-ui-map` — this plan
- amend @api/Python-Service/app/projects/frontend/ui_map.py — bindings, constants, resolver, recognizers, `origin` field, `EXTRACTOR_VERSION` 10
- amend @api/Python-Service/app/projects/frontend/parsing.py — constant resolution and URL suffixes in `_build_address`
- none @api/Python-Service/Dockerfile — no Node or Rust added
- none @api/Python-Service/app/api_contracts/conformance.py — reads the same output fields
