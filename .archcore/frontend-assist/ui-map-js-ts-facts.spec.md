---
title: "UI Map JS/TS Facts: Import-Origin Recognition on Tree-sitter"
status: accepted
tags:
  - "api"
  - "frontend"
---

## Purpose & Scope

Normative for the JS/TS facts and recognizers of the UI map extractor: how `build_ui_map` finds HTTP calls, stores, route paths and import targets in Angular, React and Vue source, parsed in-process with Tree-sitter. Dependents: the contract conformance checker (reads `http_calls`, skips `url: None`), the UI map view and its chat tool, the front-end checks, and change impact over UI maps.

Not covered: component and route assembly order, the UI map view, framework detection (`find_apps`), and the contract checks themselves.

## Surface

- Extractor and output: `build_ui_map` in @api/Python-Service/app/projects/ui_source/ui_map.py; output fields `http_calls`, `stores`, `routes`, `components`, `imports`, `notes`, `extractor_version`.
- Per-file facts: `_File` and `_scan` in the same file; syntax helpers in @api/Python-Service/app/projects/ui_source/parsing.py.
- Import resolution: `_Resolver` in @api/Python-Service/app/projects/ui_source/ui_map.py.
- New output field: `origin` on each HTTP call and store, one of `import`, `shape`, `name`.
- Parser: `tree-sitter-language-pack` pinned in @api/Python-Service/requirements.txt.

## Normative Behavior

1. WHEN the extractor scans a file, it MUST record each import binding as local name, module specifier and imported name.
2. WHEN the extractor scans a file, it MUST record the initializer of each module-level constant.
3. WHEN a URL, route path or route child is an identifier or member expression, the extractor MUST resolve it through module-level constants.
4. WHEN a call's receiver traces to `HttpClient` from `@angular/common/http`, the extractor MUST report an HTTP call.
5. WHEN a call's receiver traces to a default `axios`, `ky` or `ofetch` import or its instance, the extractor MUST report an HTTP call.
6. WHEN a `request` call's first argument is an object literal with `method` and `path` or `url` keys, the extractor MUST report an HTTP call.
7. IF a call's receiver cannot be traced to a package import and matches `_HTTP_CLIENT`, THEN the extractor MUST report an HTTP call.
8. IF a call's receiver traces to a package that is not a known HTTP client, THEN the extractor MUST NOT report an HTTP call.
9. WHEN a module-level declaration calls a store factory imported from its package, the extractor MUST report a store named by the declared variable.
10. WHEN a module-level declaration constructs `QueryClient` from `@tanstack/react-query`, the extractor MUST report a store.
11. WHEN a URL concatenation contains a conditional with an empty-string branch, the extractor MUST treat that conditional as adding nothing to the URL template.
12. WHEN the resolver reads a tsconfig, it MUST follow its `extends` chain and its `references`.
12a. WHEN the resolver resolves an import, it MUST first use the `tsconfig.json`, else `jsconfig.json`, of the importing file's folder or of the nearest folder above it, then the configs of the application's root. A config that cannot be parsed is passed over and named in the map's `notes`.
13. The extractor MUST keep every existing output field of `build_ui_map`.
14. WHEN recognition rules change, the extractor MUST increase `EXTRACTOR_VERSION`.
15. IF a store factory call has no traceable import and matches `_STORE_CALLS`, THEN the extractor MUST report a store.

## Constraints & Invariants

- Origin values: clauses 4, 5, 9 and 10 report origin `import`; clause 6 reports `shape`; clauses 7 and 15 report `name`.
- Constant resolution (clause 3) covers constants of the same file and module-level constants imported from project files.
- Store factories (clause 9): `defineStore` from `pinia`; `createSlice` and `configureStore` from `@reduxjs/toolkit`; `createStore` from `redux` and `vuex`; `create` from `zustand`; `createContext` from `react`, `react-router` and `react-router-dom`.
- The extractor MUST run in-process in the Python service, with no Node, Rust, network access or project script execution. Rationale: the UI map serves every project without analyzer-worker consent.
- Constant resolution MUST stop after 6 hops. Rationale: bounds work on re-export chains and cycles.
- Output order MUST stay deterministic: sorted file traversal, definitions in source order.
- The file, item and byte caps (`MAX_FILES`, `MAX_ITEMS`, `MAX_FILE_BYTES`) MUST stay unchanged.
- An HTTP call or store with origin `name` MUST carry the same fields as one with origin `import`.

## Failure Behavior

1. IF a tsconfig named by `extends` or `references` is missing or unreadable, THEN the resolver MUST continue with the readable configuration and `_Resolver` rules.
2. IF constant resolution meets a cycle or exceeds 6 hops, THEN the extractor MUST treat the value as unknown.
3. IF a file contains syntax errors, THEN the extractor MUST keep the facts Tree-sitter recovered from that file.
4. IF a call's URL cannot be built, THEN the extractor MUST report the call with `url: None`.

## Conformance

An implementation conforms when it meets every clause above, every invariant, and every failure rule. Recall and precision on the four pinned samples of the Oxc facts spike are the acceptance benchmark, measured by the plan that implements this spec.

Check map (@api/Python-Service/app/tests/test_frontend_ui_map.py):

- 1: `test_ui_map_records_import_bindings`
- 2: `test_ui_map_records_module_constants`
- 3: `test_ui_map_follows_constants_across_files`
- 4: `test_ui_map_angular_http_client_by_import`
- 5: `test_ui_map_axios_instance_by_import`
- 6: `test_ui_map_request_config_call_is_http`
- 7: `test_ui_map_name_fallback_is_flagged`
- 8: `test_ui_map_ignores_non_client_package_receivers`
- 9: `test_ui_map_stores_by_import_origin`
- 10: `test_ui_map_query_client_is_store`
- 11: `test_ui_map_optional_url_suffix`
- 12: `test_ui_map_resolver_reads_tsconfig_extends_and_references`
- 13: `test_ui_map_output_keeps_fields`
- 14: `test_ui_map_extractor_version_increased`
- 15: `test_ui_map_store_name_fallback_is_flagged`
- 12a: `test_ui_map_uses_nearest_config`
- F1: `test_ui_map_resolver_survives_missing_tsconfig_reference`
- F2: `test_ui_map_constant_resolution_stops_on_cycle`
- F3: `test_ui_map_keeps_facts_from_broken_files`
- F4: `test_ui_map_reports_unbuilt_urls_as_none`

Example: Given `export const api = axios.create()` in `api.ts` and `api.get('/tags')` in `tags.ts`, When the UI map is built, Then `http_calls` holds GET `/tags` from `tags.ts` with origin `import`.

## Clarifications

- 2026-12-04: when a receiver cannot be traced to a package import, the extractor falls back to the `_HTTP_CLIENT` name regex and flags the call with origin `name`; stores follow the same rule with `_STORE_CALLS` (user's choice over "import origin only" and an unflagged fallback).
