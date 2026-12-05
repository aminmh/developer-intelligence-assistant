---
title: "Spike: Oxc as the JS/TS Facts Producer in the Analyzer Worker"
status: accepted
tags:
  - "api"
  - "frontend"
---

## Goal

Decide whether Oxc replaces Tree-sitter as the producer of JS/TS front-end facts — imports and exports with resolved targets, calls with literal arguments, decorators, JSX and template tags, class fields — for the facts layer of the planned UI map split into facts, framework recognizers and assembly.

Today the UI map reads Tree-sitter syntax in-process in the Python service (@api/Python-Service/app/projects/frontend/ui_map.py, @api/Python-Service/app/projects/frontend/parsing.py) and identifies HTTP clients by name (`_HTTP_CLIENT`) and stores by function name (`_STORE_CALLS`). The Python service image has no Node or Rust; the analyzer worker image has Node 24.22.1 and already runs `scip-typescript` (@api/analyzer-worker/Dockerfile). SWC was considered and set aside: it needs the same new toolchain, parses no Vue or Angular templates, and offers no import resolver.

Timebox: 3 working days [assumption]. Used: 1 day (2026-12-04).

## Questions

1. Does Oxc (`oxc-parser`, `oxc-resolver`) run in the worker image with pinned, integrity-checked versions, no run-time download and no project script execution, and is scope analysis reachable without a Rust binary?
2. On one Angular, one React and one Vue sample, does Oxc reach higher recall on hand-labelled HTTP calls, components, routes and stores than the Tree-sitter UI map, with precision no more than 2 points lower?
3. Does `oxc-resolver` resolve a larger share of imports — tsconfig `extends` and `paths`, bundler aliases, `index` re-exports, workspace packages — than `_Resolver`?
4. On 10 files per sample truncated mid-function, how many facts does each producer still return?
5. What are the median wall time per sample, the facts JSON size, and the worker image size change?

## Findings

Method: branch `spike/oxc-facts` of the api repository, commits d700d6f (scorer) to 856ab90 (held-out run); plan proofs record each check. Samples pinned by commit: Angular `gothinkster/angular-realworld-example-app` a7a19c5 (Angular 21.2), React `yurisldk/realworld-react-fsd` 969709a (React 19, react-router 7), Vue `mutoe/vue3-realworld-example-app` 741c215 (Vue 3.5, Pinia 3), held-out React `angelguzmaning/ts-redux-react-realworld-example-app` cb39756 (React 17, Redux Toolkit, axios). Gold sets were labelled from source by agents that did not read either extractor. Oxc facts come from `@api/analyzer-worker/oxc_spike/facts.mjs` (written for the spike, binding-aware recognizers) run in the worker image; Tree-sitter facts from the unchanged `build_ui_map`. Scores: `@api/Python-Service/app/tests/fixtures/oxc_spike/out/results-angular-react-vue.json`, `results-heldout.json`.

Bias: `facts.mjs` was corrected against its misses on the three tuned samples (Vue resolver fallback, React route arrays, Angular same-path child, conditional URL suffix); the UI map was not tuned to them. Those scores are an upper bound for Oxc. The held-out sample was labelled after `facts.mjs` was frozen at 8ac0dac and is the unbiased comparison.

Recall / precision in percent (`-` = nothing labelled or nothing found):

| Sample | Producer | HTTP calls | Components | Routes | Stores | Local imports resolved |
|---|---|---|---|---|---|---|
| Angular | Tree-sitter | 94 / 94 | 100 / 100 | 100 / 77 | 100 / 100 | 99% |
| Angular | Oxc | 100 / 100 | 100 / 100 | 100 / 100 | 100 / 100 | 100% |
| React | Tree-sitter | - / 0 | 100 / 100 | 0 / 0 | 50 / 100 | 76% |
| React | Oxc | - / - | 100 / 100 | 100 / 100 | 100 / 100 | 78% |
| Vue | Tree-sitter | 0 / 0 | 100 / 100 | 100 / 92 | 100 / 100 | 100% |
| Vue | Oxc | 100 / 100 | 100 / 100 | 100 / 100 | 100 / 100 | 100% |
| Held-out | Tree-sitter | 68 / 68 | 100 / 100 | 0 / 0 | 100 / 100 | 99% |
| Held-out | Oxc | 100 / 100 | 100 / 100 | 0 / - | 100 / 100 | 100% |

1. Q1 — yes for running, no for scope analysis. `oxc-parser` 0.159.0 and `oxc-resolver` 11.24.2 install with `npm ci --ignore-scripts` against a lockfile with integrity hashes, add 7.8 MB (one `linux-arm64-gnu` binding each) and run on the image's Node 24.22.1 with `--network none --read-only`. The npm packages expose parsing, a visitor and the module record (imports, exports, dynamic imports), not scope analysis; that needs the Rust crate `oxc_semantic` behind a binary, which was not built. The spike checked bindings from the module record instead (`isImport` in `facts.mjs`). The first worker image build failed in the unrelated Psalm `composer install` stage; the rebuild passed.
2. Q2 — Oxc scores higher, but the parser is not the cause. Across all four samples, recall on HTTP calls plus components is 162/188 (86%) for Tree-sitter and 188/188 (100%) for Oxc, precision 95% and 100%; this meets the plan's numeric rule. Every Tree-sitter miss traces to recognizer logic that Tree-sitter syntax could also carry: the Vue generated client's `this.request({path, method})` and the held-out axios calls do not match the `_HTTP_CLIENT` name regex or build no URL (`url: None`); React's route paths are constants in other files (`articlePaths.delete`); `new QueryClient()` is not in `_STORE_CALLS`. On the held-out sample Oxc found 0 of 8 routes because `facts.mjs` has no JSX `<Route path>` recognizer, while the UI map found 3 of the 8 paths without their component files: recognizer coverage, not the parser, decided each kind.
3. Q3 — about equal. Local imports resolved: Tree-sitter 99/76/100/99%, Oxc 100/78/100/100% (Angular, React, Vue, held-out). Every unresolved React import points into `src/shared/api/generated/`, which the repository does not contain (Orval output). With `references: "auto"`, one missing referenced tsconfig (`playwright/tsconfig.json` in the Vue sample) made `oxc-resolver` fail every lookup, 0% until `facts.mjs` fell back to the tsconfig without references.
4. Q4 — Tree-sitter keeps more. On any syntax error `oxc-parser` returns an empty `program`, but keeps the module record. AST facts (HTTP calls, components, stores) kept from the 10 broken files: Angular 10% Tree-sitter vs 0% Oxc, React 0% vs 0%, Vue 80% vs 80% (file-level `.vue` components). Imports kept: 100/91/100% Tree-sitter, 100/92/100% Oxc.
5. Q5 — no speed difference at this size. Median extraction per sample (3 runs): Tree-sitter 0.029–0.045 s in-process, Oxc 0.037–0.055 s in a container limited to 2 CPUs and 1 GB; a whole `docker run` of the Oxc script takes 0.35–0.42 s, mostly container and Node start. Facts JSON 18–41 KB per sample for both. Worker image +7.8 MB.

Outcome — refine, do not switch parsers now. The measured gains come from recognizer design: checking where a name is imported from, following constants across files, recognizing object-configured requests. These fit the planned Python facts layer on Tree-sitter. Moving facts to Oxc would add a second language for extractor code and tie the UI map to the analyzer worker, which needs per-project consent and Developer Mode (remote analyzer worker spec, clauses 2 and 22), while the UI map runs in-process today. It would also lose facts from files with syntax errors. Revised claims for the conductor: amend the UI map facts layer to carry import bindings and cross-file constant values; replace name-based HTTP client and store matching with import-origin checks; add `new QueryClient()` and object-configured `request({path|url, method})` recognition; add tsconfig `extends`/`references` handling with a fallback to `_Resolver`. Reconsider Oxc if the facts layer moves into the worker for other reasons, or if a Rust `oxc_semantic` binary is needed for scope analysis.
