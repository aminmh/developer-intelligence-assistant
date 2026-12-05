---
title: "Make the Regression Report Readable on Large Projects"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Goal

Implement @.archcore/regression/regression-report-triage.spec.md, so that a developer opening the Regression tab for skiplanner-api sees within one screen: whether the change is safe, the few items that need attention, and how much the check could not verify. Detail moves into paged, filterable tabs.

Baseline (2026-12-04, api `release.1.0`, web `release.1.0` f4a7f42): check `rc_e5fc579041cf496ba79c5e97839bbc0e` for skiplanner has a 4,943,349-byte `report_json` with 5,475 symbols (about 2,500 under `tests/`, about 600 under `migrations/`), 5,031 uncovered (2,375 of them repeat a `not_covered` symbol row), 382 routes, 52 package changes and 3 introduced Semgrep findings. Review: 15 reviewed, 1,537 skipped (`budget`). All 5 `suspected_regression` rows are `DoctrineMigrations\…::getDescription`, because @api/Python-Service/app/regression/equivalence.py reviews in input order. @web/src/components/regression/RegressionCheck.vue (332 lines) renders every row of every section on one page.

## Tasks

### Phase 1: Backend roles, review order, summary and rows

1. [x] T1 Add `CODE_ROLES` capability, `CodeRoleRecord`, and Symfony and Laravel role providers

   - files: @api/Python-Service/app/agent/core/capability.py @api/Python-Service/app/agent/core/records.py @api/Python-Service/app/agent/interfaces/capabilities.py @api/Python-Service/app/agent/plugins/frameworks/symfony/code_roles.py @api/Python-Service/app/agent/plugins/frameworks/symfony/plugin.py @api/Python-Service/app/agent/plugins/frameworks/laravel/code_roles.py @api/Python-Service/app/agent/plugins/frameworks/laravel/plugin.py @api/Python-Service/app/tests/test_regression_check.py
   - covers: regression-report-triage#1-2, regression-report-triage#F1
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_check.py -k code_roles` passes
   - proof: `python -m pytest tests/test_regression_check.py -k code_roles` in the `api-python-api` image @ acba59b

2. [x] T2 Set symbol roles; exclude non-production from counts, uncovered, review, gate and tool

   - files: @api/Python-Service/app/regression/service.py @api/Python-Service/app/regression/model.py @api/Python-Service/app/regression/coverage.py @api/Python-Service/app/release/gate.py @api/Python-Service/app/agent_tools/regression.py @api/Python-Service/app/tests/test_regression_check.py @api/Python-Service/app/tests/test_release_gate.py @api/Python-Service/app/tests/test_navigation_tools.py
   - covers: regression-report-triage#3-4
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_check.py tests/test_release_gate.py tests/test_navigation_tools.py -k "code_roles or non_production"` passes
   - proof: `python -m pytest tests/test_regression_check.py tests/test_release_gate.py tests/test_navigation_tools.py -k "code_roles or non_production"` in the `api-python-api` image @ 5b8650f

3. [x] T3 Order equivalence review by route reach, then impacted caller count

   - files: @api/Python-Service/app/regression/equivalence.py @api/Python-Service/app/tests/test_regression_equivalence.py
   - covers: regression-report-triage#5-6
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_equivalence.py -k review_order` passes
   - proof: `python -m pytest tests/test_regression_equivalence.py -k review_order` in the `api-python-api` image @ f51e1c9

4. [x] T4 Build the check summary: attention list, review counts, impact reasons, size warning

   - files: @api/Python-Service/app/regression/summary.py @api/Python-Service/app/regression/http.py @api/Python-Service/app/tests/test_regression_check.py
   - covers: regression-report-triage#7-11, regression-report-triage#F3
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_check.py -k summary_attention_and_review_counts` passes
   - proof: `python -m pytest tests/test_regression_check.py -k summary_attention_and_review_counts` in the `api-python-api` image @ 1f1add1

5. [x] T5 Add the paged, filtered rows route and its web proxy

   - files: @api/Python-Service/app/regression/summary.py @api/Python-Service/app/regression/http.py @api/Python-Service/app/tests/test_regression_check.py @web/src/server/regressionRoutes.ts @web/tests/regressionRoutes.test.ts
   - covers: regression-report-triage#12, regression-report-triage#F2
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_check.py -k rows_paged_and_filtered` and web `npx tsx --test tests/regressionRoutes.test.ts` pass
   - proof: `python -m pytest tests/test_regression_check.py -k rows_paged_and_filtered` in the `api-python-api` image @ 1f1add1 (api) and `npx tsx --test tests/regressionRoutes.test.ts` @ 5d6f6ce (web)

### Phase 2: Triage view

Expanded 2026-12-04 after Phase 1 was proven. Pure view logic (labels, base preselection, grouping by file, attention targets) lives in `regressionView.ts` so a node test covers it without a browser. Shape agreed on 2026-12-04: split @web/src/components/regression/RegressionCheck.vue into `RegressionHeader.vue` (pair, verdict chips, review and impact coverage, size warning), `RegressionAttention.vue`, and tab components `RegressionRoutes.vue`, `RegressionChangedCode.vue` (grouped by file, collapsed "Tests & migrations" group), `RegressionDependencies.vue` (packages and upgrade notes), `RegressionStaticRules.vue`, plus the existing `ReplayPanel.vue` and the test download under "Replay & tests". A shared `useRegressionRows` composable pages and filters through the rows route.

6. [x] T6 Add view helpers, shared types and the `useRegressionRows` paging composable

   - files: @web/src/components/regression/regressionView.ts @web/src/components/regression/useRegressionRows.ts @web/tests/regressionView.test.ts
   - covers: regression-report-triage#14-16
   - done when: web `npx tsx --test tests/regressionView.test.ts` passes
   - proof: `npx tsx --test tests/regressionView.test.ts` @ 45a9395 (web)

7. [x] T7 Add the header, attention list and tabbed layout to the Regression check view

   - files: @web/src/components/regression/RegressionCheck.vue @web/src/components/regression/RegressionHeader.vue @web/src/components/regression/RegressionAttention.vue
   - covers: regression-report-triage#13, regression-report-triage#16
   - done when: web `npm run lint` and `npx vite build` pass
   - proof: `npm run lint` and `npx vite build` @ 01ab8b6 (web)

8. [x] T8 Add the paged Routes, Changed code, Dependencies and Static rules tabs

   - files: @web/src/components/regression/RegressionRoutes.vue @web/src/components/regression/RegressionChangedCode.vue @web/src/components/regression/RegressionDependencies.vue @web/src/components/regression/RegressionStaticRules.vue @web/src/components/regression/RowsPager.vue
   - covers: regression-report-triage#14-15
   - done when: web `npm run lint`, `npx vite build` and `npx tsx --test tests/regressionView.test.ts tests/regressionRoutes.test.ts` pass
   - proof: `npm run lint`, `npx vite build` and `npx tsx --test tests/regressionView.test.ts tests/regressionRoutes.test.ts` @ e2b8472 (web)

### Phase 3: Verify on skiplanner-api

Expanded 2026-12-04 after Phase 2 was proven.

9. [ ] T9 Re-run the skiplanner pair and confirm the triage view and a live review in the browser

   - files: none (verification only)
   - covers: regression-report-triage Conformance example
   - done when: the re-run check shows no non-production attention item, a check read under 100 KB, and 15 reviewed production symbols
   - proof: — (first two met by check `rc_366e2dbeb32b42e88fc2da29422af77d`; the live review is under Waiting on)

## Waiting on

- A reachable model for equivalence review on skiplanner: the local Ollama at `host.docker.internal:11434` refused connections from both `python_api` and the side API on 2026-12-04, and skiplanner has no remote-model consent, so the re-run reviewed 0 symbols (`model_unavailable`). Start Ollama or grant remote consent, then re-run the pair. (owner: user)

## Acceptance Criteria

- Re-running the skiplanner-api pair gives no `suspected_regression` on any test or migration symbol, and the 15 reviews go to production symbols that routes depend on.
- `GET …/regression-checks/{id}` for that check returns under 100 KB; every row list loads in pages of at most 100.
- Above the tabs, the Regression tab shows only the header and at most 20 attention items; "Not covered" never lists a row a second time.
- pizza-builder checks from the parent plan still give the same route verdicts.
- `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_*.py tests/test_release_gate.py tests/test_navigation_tools.py` and web `npm test`, `npm run lint`, `npx vite build` pass.

## Dependencies

- @.archcore/regression/regression-report-triage.spec.md: the contract.
- @.archcore/regression/regression-verdicts-cover-production-code-only.adr.md: the code-roles decision.
- @.archcore/regression/regression-check.spec.md: the evidence this plan only reorganizes.
- Hazard: the release gate's findings change for existing projects once non-production symbols are skipped → gate test in T2; stored checks without roles count as all-production (F3).
- Hazard: plugins other than Symfony and Laravel get no roles → `partial` entry (F1); no worse than today.
- Hazard: reading the whole 4.9 MB `report_json` to build each rows page is slow → measured in T4 on the real skiplanner report: parse 13 ms, summary 2 ms (4 KB response), a 50-row symbols page 2 ms (28 KB). No cache needed.

## Clarifications

- 2026-12-04: work is on branch `feature/regression-triage` in worktrees `api/.claude/worktrees/regression-triage` and `web/.claude/worktrees/regression-triage`, both from local `release.1.0` (api ae1670f, web f4a7f42). Not pushed: the local clones use the split layout, so publishing means rebuilding the commits onto the monorepo's `release.1.0`.
- 2026-12-04: Python checks ran as `docker run --rm -v <worktree app>:/app -w /app api-python-api python -m pytest ...`, the same image `docker compose run python-api` uses. Two failures exist on unmodified `release.1.0` and are unrelated: `test_release_gate.py::test_acceptance_carries_to_new_candidate` and `test_regression_replay.py::test_routes_probes_settings_runs_and_report`. With Phase 1, the regression, gate, tool and capability suites give 148 passed plus those 2.
- 2026-12-04, as built: roles take the longest matching pattern, not the first; attention items put confirmed evidence first (replay difference, breaking contract, ERROR rule, then removed while called, model-judged regression, runtime package upgrade). The spec was updated to match. Characterization symbol tests also skip non-production symbols, and the agent tool lists worst verdicts first.

- 2026-12-04, Phase 3 live check. Setup: a side container from the `api-python-api` image ran a minimal app (worktree regression routes; every other path forwarded to the running `python_api`, so no startup job ran twice) with the main checkout's `snapshots/`; the worktree web server ran on localhost:3100 in development auth against it. Both were removed afterwards.
  - Old check `rc_e5fc5790…` in the new view: 4,498-byte read (was 4.9 MB), its 5 migration items shown with the "run it again" note.
  - Re-run `rc_366e2dbeb32b42e88fc2da29422af77d` (same pair): roles production 2,202, test 2,573, migration 700; 0 suspected regressions; 0 attention items; 2,836-byte read; 382 routes, 52 packages and 7 rule findings in paged tabs; size warning shown. The headline read "No regression found, but 263 routes and 1,985 symbols have no test, runtime or replay evidence".
  - Found and fixed: the size warning printed `2202` without a separator (api 5e66199); tabs' accessible names ran label and count together (web 6376ed5).
  - Not verified live: review order (no model reachable; unit tests cover it), replay and test download inside the new tab (unchanged components, moved only).

- 2026-12-04: published as PR #46 (https://github.com/aminmh/developer-intelligence-assistant/pull/46), branch `feature/regression-triage` into `release.1.1.1` at the user's request. The 10 split-layout commits (api acba59b..5e66199 under `api/`, web 5d6f6ce..6376ed5 under `web/`) applied cleanly onto release.1.1.1 54cf321 as new commits. On that tree: the Python regression, gate, tool and capability suites 148 passed with the same 2 failures that plain release.1.1.1 shows; web 15 tests, `npm run lint` and `vite build` passed.

## Declared Delta

- create spec regression-report-triage
- create adr regression-verdicts-cover-production-code-only
- none spec regression-check — evidence rules unchanged; clause 6's `uncovered` stays in the stored report
- none spec release-readiness-gate — reads the same report; non-production skip is recorded in regression-report-triage#4
