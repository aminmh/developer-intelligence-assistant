---
title: "Run the Oxc JS/TS Facts Spike in the Analyzer Worker Image"
status: draft
tags:
  - "api"
  - "frontend"
---

## Goal

Measure whether Oxc, run inside the analyzer worker image, yields better JS/TS front-end facts than the Tree-sitter UI map (@api/Python-Service/app/projects/frontend/ui_map.py) on one Angular, one React and one Vue sample. The result answers the questions of the Oxc facts spike and decides which parser feeds the facts layer of the planned facts / recognizers / assembly split.

All spike code lives on the branch `spike/oxc-facts` and is discarded after the write-up. Nothing merges into the mainline. The Python service image (@api/Python-Service/Dockerfile) stays unchanged: it has no Node or Rust, while the worker image already pins Node 24.22.1 and installs `scip-typescript` from npm with install scripts disabled (@api/analyzer-worker/Dockerfile).

Timebox: 3 working days [assumption]. When the timebox ends, the write-up records what was measured and names the unmeasured questions.

## Tasks

### Phase 1: Measure both producers

1. [x] T1 Add a scorer comparing a facts file with gold sets by recall and precision

   - files: @api/Python-Service/app/spike_oxc/score.py @api/Python-Service/app/tests/test_oxc_spike.py
   - covers: none
   - done when: `docker compose -p api run --rm --no-deps python-api python -m pytest tests/test_oxc_spike.py -k scoring` passes
   - proof: `docker compose -p api run --rm --no-deps python-api python -m pytest tests/test_oxc_spike.py -k scoring` @ d700d6f

2. [x] T2 Vendor three pinned samples with gold labels and ten truncated files each

   - files: @api/Python-Service/app/tests/fixtures/oxc_spike/ @api/Python-Service/app/tests/test_oxc_spike.py @api/Python-Service/app/spike_oxc/make_broken.py
   - covers: none
   - done when: `docker compose -p api run --rm --no-deps python-api python -m pytest tests/test_oxc_spike.py -k gold` passes "each sample has a pinned commit, gold sets and 10 broken files"
   - proof: `docker compose -p api run --rm --no-deps python-api python -m pytest tests/test_oxc_spike.py -k gold` @ 5397b51

3. [x] T3 Export Tree-sitter UI map results for each sample in the shared facts shape

   - files: @api/Python-Service/app/spike_oxc/treesitter_facts.py @api/Python-Service/app/tests/test_oxc_spike.py
   - covers: none
   - done when: `docker compose -p api run --rm --no-deps python-api python -m pytest tests/test_oxc_spike.py -k baseline` passes
   - proof: `docker compose -p api run --rm --no-deps python-api python -m pytest tests/test_oxc_spike.py -k baseline` @ 9b4b674

4. [x] T4 Add pinned oxc-parser and oxc-resolver to the worker image with a facts script

   - files: @api/analyzer-worker/Dockerfile @api/analyzer-worker/oxc_spike/facts.mjs @api/analyzer-worker/oxc_spike/package.json @api/analyzer-worker/oxc_spike/package-lock.json
   - covers: none
   - done when: run from `api/`, `docker build -t oxc-spike-worker -f analyzer-worker/Dockerfile . && docker run --rm --network none --read-only -v "$PWD/Python-Service/app/tests/fixtures/oxc_spike/react:/src:ro" --entrypoint node oxc-spike-worker /opt/analyzer-worker/oxc_spike/facts.mjs /src` exits 0 and prints facts JSON
   - proof: `docker build -t oxc-spike-worker -f analyzer-worker/Dockerfile . && docker run --rm --network none --read-only -v "$PWD/Python-Service/app/tests/fixtures/oxc_spike/react:/src:ro" --entrypoint node oxc-spike-worker /opt/analyzer-worker/oxc_spike/facts.mjs /src` @ 8ac0dac

5. [x] T5 Run both producers on each sample and print scores, resolution rate and wall time

   - files: @api/Python-Service/app/spike_oxc/compare.py @api/analyzer-worker/oxc_spike/run_oxc.sh
   - covers: none
   - done when: `docker compose -p api run --rm --no-deps python-api python -m spike_oxc.compare --samples angular,react,vue --oxc-facts tests/fixtures/oxc_spike/out` exits 0 and prints one row per producer and sample
   - proof: `docker compose -p api run --rm --no-deps python-api python -m spike_oxc.compare --samples angular,react,vue --oxc-facts tests/fixtures/oxc_spike/out` @ d923b5a

6. [x] T6 Score both producers unchanged on a held-out sample labelled after freezing facts.mjs

   - files: @api/Python-Service/app/tests/fixtures/oxc_spike/ @api/Python-Service/app/tests/test_oxc_spike.py @api/Python-Service/app/spike_oxc/compare.py @api/analyzer-worker/oxc_spike/run_oxc.sh
   - covers: none
   - done when: `docker compose -p api run --rm --no-deps python-api python -m spike_oxc.compare --samples heldout --oxc-facts tests/fixtures/oxc_spike/out` exits 0 and prints one row per producer
   - proof: `docker compose -p api run --rm --no-deps python-api python -m spike_oxc.compare --samples heldout --oxc-facts tests/fixtures/oxc_spike/out` @ 856ab90

Task notes:

- Facts shape (T1, T3, T4): one JSON object per sample with `http_calls` (method, URL template, file, line), `components` (name, file, line, child tags), `routes` (path, component file), `stores` (name, kind, file), `imports` (specifier, resolved file or `null`) and `parse_errors` (file, count).
- Gold sets (T2): labelled by hand from the sample source. Matching (@api/Python-Service/app/spike_oxc/score.py): an HTTP call needs the same method, normalized URL template, file and line ±2; a component or store the same name and file; a route the same normalized path, and the same component file when the gold entry names one. Imports are not labelled: the score is the share of project-local specifiers that resolve to a file.
- Commands run from `api/` in the worktree; `-p api` reuses the built `api-python-api` image instead of building one per worktree.
- Broken files (T2): 10 files per sample, each truncated in the middle of its first function body of 4+ lines, in `tests/fixtures/oxc_spike/broken/<sample>/` (@api/Python-Service/app/spike_oxc/make_broken.py). A `.vue` copy keeps its `</script>` and template.
- Samples as vendored in T2: Angular `gothinkster/angular-realworld-example-app` a7a19c5 (Angular 21.2), React `yurisldk/realworld-react-fsd` 969709a (React 19, react-router 7, TanStack Query; replaces `gothinkster/react-redux-realworld-example-app`, which is React 16 with class components), Vue `mutoe/vue3-realworld-example-app` 741c215 (Vue 3.5, Pinia 3). Gold sizes: Angular 18 HTTP calls, 18 components, 10 routes, 6 stores; React 0, 50, 19, 2; Vue 19, 22, 11, 1.
- The React sample calls its API only through an Orval client generated at build time and not committed (`src/shared/api/generated/`), so no endpoint URL is visible: React tests HTTP false positives only. The Vue sample's endpoints sit in a committed swagger-typescript-api client (`src/services/api.ts`).
- T4 follows the worker image rules of the remote analyzer worker spec: exact versions with npm integrity check at build time (clause 19), no download at run time (clause 20), fixed arguments (clause 7), no project script runs (clause 8). The spike runs the script with `docker run --network none` instead of adding an `oxc` analyzer to `/v1/jobs` (@api/analyzer-worker/worker.py); that wiring belongs to the adoption plan, if one follows.
- T4 also records whether scope analysis (binding of each identifier to its import or declaration) is reachable from the npm packages. [assumption] `oxc-parser` returns the AST and a module record of imports and exports, while full scope analysis may need the Rust crate `oxc_semantic` through a small binary. The spike notes the answer and does not build that binary inside the timebox.
- T6 exists because the Oxc recognizers in `facts.mjs` were corrected against misses on the three T2 samples, while the Tree-sitter UI map was not tuned to them: T1–T5 scores are an upper bound for Oxc. The held-out sample is `angelguzmaning/ts-redux-react-realworld-example-app` (MIT; React 17, Redux Toolkit, axios, React Router 5), which has visible axios endpoints that the T2 React sample lacks. `facts.mjs` is not changed after the T4 commit (8ac0dac); `git diff 8ac0dac -- analyzer-worker/oxc_spike/facts.mjs` is empty at 856ab90.
- T5 runs Tree-sitter in the `python-api` container and reads Oxc facts written by the T4 container into `tests/fixtures/oxc_spike/out/`. Wall time is measured per producer per sample, three runs, median reported.

## Clarifications

- Samples [assumption]: the RealWorld ("Conduit") front ends for Angular, React and Vue, because all three call the same documented API, so HTTP call gold sets are comparable. IF a RealWorld app uses outdated idioms (Vue 2 options API, React class components, Angular NgModules only), THEN T2 picks an MIT-licensed sample that uses Vue 3 `<script setup>` with Pinia, React hooks with React Router 6 or later, or Angular standalone components. The user may name other samples before T2.
- Timebox [assumption]: 3 working days, set without user input.
- Decision rule for the recommendation [assumption]: proceed with Oxc as the JS/TS facts producer IF it runs in the worker image within clauses 7, 8, 19 and 20, AND its recall on HTTP calls plus components exceeds Tree-sitter's by at least 10 points with precision no more than 2 points lower, AND it resolves a larger share of imports. Otherwise keep Tree-sitter and fix import resolution in `_Resolver` (@api/Python-Service/app/projects/frontend/ui_map.py).

## Acceptance Criteria

- T1–T6 are proven on `spike/oxc-facts`.
- The spike rnd Findings records, per sample and producer: recall and precision for HTTP calls, components, routes and stores; resolved-import share; facts kept from the 10 broken files; median wall time; worker image size change.
- The spike rnd Findings answers each spike question or names it as unanswered within the timebox.
- `git log main..spike/oxc-facts` is not merged; the write-up names the branch or states that it was deleted.

## Dependencies

- Docker on the machine that runs the spike, able to build @api/analyzer-worker/Dockerfile.
- npm registry access at image build time for `oxc-parser` and `oxc-resolver`; versions pinned in T4 at the newest release at least two weeks old.
- The facts layer this spike feeds is defined by the accepted decision that framework knowledge lives in plugins over language facts.

## Declared Delta

- create rnd `oxc-js-ts-facts-spike` — the spike questions and, after T5, the probe outcome
- create plan `run-the-oxc-facts-spike` — this plan
- none @api/Python-Service/app/projects/frontend/ui_map.py — read as the baseline, not changed
- none @api/Python-Service/Dockerfile — unchanged; no Node or Rust added
- none @api/analyzer-worker/Dockerfile on the mainline — changed only on `spike/oxc-facts`
