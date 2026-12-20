---
title: "Implement Checks for Agent-Written Tests, on Both Sides of the API"
status: draft
tags:
  - "api"
  - "regression"
  - "release"
  - "agent-tools"
---

## Goal

Make DIA the independent check on tests that coding agents write: flag test changes that make a failure go away, check front-end mocks against the back end DIA indexes, and give agents tools that say what to test and check what they wrote. The contract is @.archcore/agent-test-checks/agent-written-test-checks.spec.md.

Baseline (2026-12-19, branch `feature/python-legacy-testing` at a3397a7): language plugins list tests (`test_conventions`) but not their assertions; the regression check compares two revisions; the release gate turns its evidence into findings; verification reads uploaded reports but keeps only survivor counts per file; DIA's chat has `regression_check` as its only testing tool; `/api/ide` serves editors and CI; there is no MCP server. Contract attachments link consumers and providers, and the UI map knows which components call which operation, but it skips test files, so front-end mocks are never read.

Decisions: @.archcore/agent-test-checks/weakened-tests-are-found-by-comparing-test-structure.adr.md, @.archcore/agent-test-checks/weakened-test-findings-need-a-person-in-the-release-gate.adr.md, @.archcore/agent-test-checks/coding-agents-reach-dia-through-an-mcp-adapter-over-the-ide-api.adr.md, @.archcore/agent-test-checks/front-end-mocks-are-checked-against-the-back-end-dia-indexes.adr.md.

## Tasks

### Phase 1: test structure

1. [x] T1 `TEST_ASSERTIONS` capability, `TestCaseRecord`, and the Python provider (pytest, unittest: `assert` forms, `self.assert*`, `pytest.raises`, `pytest.approx`; `skip`, `skipif`, `xfail` markers; `mock.patch` and `monkeypatch` targets; `pragma: no cover`)

   - files: @api/Python-Service/app/agent/core/capability.py @api/Python-Service/app/agent/core/records.py @api/Python-Service/app/agent/interfaces/capabilities.py @api/Python-Service/app/agent/plugins/languages/python/assertions.py
   - covers: spec#1-4
   - done when: `... pytest tests/test_test_assertions.py -k python` passes
   - proof: `pytest tests/test_test_assertions.py -k python` @ 66b3a5b

2. [x] T2 JavaScript provider (Jest and Vitest `expect` chains, chai, `node:assert`, Playwright `expect`; `.skip`, `.todo`, `xit`, `.only`, `fit`, `fdescribe`; `jest.mock`, `vi.mock`, `sinon.stub` targets; `istanbul`, `c8` and `v8` ignore comments)

   - files: @api/Python-Service/app/agent/plugins/languages/javascript/assertions.py
   - covers: spec#1-4
   - done when: `... pytest tests/test_test_assertions.py -k javascript` passes
   - proof: `pytest tests/test_test_assertions.py -k javascript` @ 66b3a5b

3. [x] T3 PHP provider from the facts exporter's calls (PHPUnit `assert*`, `expectException`, `markTestSkipped`, `markTestIncomplete`; Pest `expect()` chains, `->skip()`, `->todo()`, `->only()`; `createMock` and Mockery targets). Check whether the exporter keeps comments for `@codeCoverageIgnore`; if not, add them to the exporter.

   - files: @api/Python-Service/app/agent/plugins/languages/php/assertions.py @api/Python-Service/php/src/Inspection/FactsExporter.php
   - covers: spec#1-4, spec#14
   - done when: `... pytest tests/test_test_assertions.py -k php` passes
   - proof: `pytest tests/test_test_assertions.py -k php` (with the PHP CLI) @ 66b3a5b

4. [x] T4 Strictness order per runner, threshold readers (pytest-cov `fail_under`, `.coveragerc`, Jest and Vitest coverage thresholds, Infection `minMsi` and `minCoveredMsi`, Stryker `thresholds.break`) and snapshot paths (`__snapshots__/*.snap`, syrupy `.ambr`, Pest and spatie snapshots)

   - files: @api/Python-Service/app/testguard/strength.py @api/Python-Service/app/testguard/config.py
   - covers: spec#9-10, spec#13
   - done when: `... pytest tests/test_testguard.py -k "strength or threshold or snapshot"` passes
   - proof: `pytest tests/test_testguard.py -k "strength or threshold or snapshot"` @ 66b3a5b

### Phase 2: the weakened-test check

5. [x] T5 Matching and the ten single-side signals; `test_changes` in the regression report through `static_evidence`

   - files: @api/Python-Service/app/testguard/compare.py @api/Python-Service/app/testguard/service.py @api/Python-Service/app/regression/service.py @api/Python-Service/app/regression/model.py
   - covers: spec#4-16, F1
   - done when: `... pytest tests/test_testguard.py` passes with a base and candidate fixture per signal and runner
   - proof: `pytest tests/test_testguard.py` @ 7170326

6. [x] T6 Release gate check `tests`, category `test_integrity`, effects and acceptance keys; refuse token acceptances

   - files: @api/Python-Service/app/release/gate.py @web/src/server/ideRoutes.ts
   - covers: spec#17-21
   - done when: `... pytest tests/test_release_gate.py -k test_integrity` passes
   - note: token acceptances were already refused: `access(..., operate=true)` in @web/src/server/releaseGateRoutes.ts answers 403 to every `ide_` bearer, which covers personal, teammate and CI tokens; `ideRoutes.ts` needed no change. Policy version is 5.
   - proof: `pytest tests/test_release_gate.py -k test_integrity` @ da2edbb

7. [x] T7 "Test changes" panel in the regression check view and `test_integrity` rows in the release gate panel; route `GET /projects/{p}/regression-checks/{c}/test-changes` and its proxy

   - files: @api/Python-Service/app/testguard/http.py @web/src/server/regressionRoutes.ts @web/src/components/regression/TestChanges.vue
   - covers: spec#16
   - done when: `npx tsx --test tests/regressionRoutes.test.ts` passes and the panel shows a fixture check
   - note: the release gate panel lists checks and categories by name, so the `tests` check and `test integrity` rows needed no change there.
   - proof: `npx tsx --test tests/regressionRoutes.test.ts`, and the panel rendered with a fixture in Chromium (done and running states, no console errors) @ a38ba7e

### Phase 3: tools

8. [x] T8 Survivors in mutation summaries (Stryker `location.start.line`, `mutatorName`, `replacement`; Infection `originalStartLine`, `mutatorName`), at most 200

   - files: @api/Python-Service/app/bootstrap/reports.py @api/Python-Service/app/bootstrap/verify.py
   - covers: spec#31, F4
   - done when: `... pytest tests/test_bootstrapper.py -k survivors` passes
   - proof: `pytest tests/test_bootstrapper.py -k survivors` @ e8d0cb8

9. [x] T9 Tool handlers and built-in registration; route `GET /projects/{p}/test-targets`

   - files: @api/Python-Service/app/agent_tools/testing.py @api/Python-Service/app/agent_tools/builtins.py @api/Python-Service/app/bootstrap/http.py
   - covers: spec#22-26, spec#29, F2-F3
   - done when: `... pytest tests/test_agent_testing_tools.py` passes
   - note: `test_verification` reports `mutation.changed_lines` (survivors on changed lines, matched by path suffix) rather than a score: reports keep survivors but not killed mutants per line, so a changed-lines score cannot be computed. In the chat, the runtime's 32 KB argument cap limits `upload_test_report`; the IDE route takes 10 MB.
   - proof: `pytest tests/test_agent_testing_tools.py` @ 1f0b1ed

10. [x] T10 IDE routes for the first four tools (`api_fixtures` comes in T17); operator-token rule for uploads

    - files: @web/src/server/ideRoutes.ts @web/tests/ideRoutes.test.ts
    - covers: spec#27-28
    - done when: `npx tsx --test tests/ideRoutes.test.ts` passes
    - note: one route, `POST /api/ide/projects/{p}/test-tools/{tool}`, forwards to `POST /projects/{p}/test-tools/{tool}` in @api/Python-Service/app/testguard/http.py, which resolves the commit and runs the chat's handler. Tests sit in @web/tests/ideTestToolRoutes.test.ts, on the shared IDE harness.
    - proof: `npx tsx --test tests/ideRoutes.test.ts tests/ideTestToolRoutes.test.ts` @ 212dc22

11. [x] T11 MCP adapter: stdio server, the first four tools, `DIA_URL` and `DIA_TOKEN`, README with Claude Code and Cursor setup

    - files: @ide/mcp/
    - covers: spec#30, F5
    - done when: `npm test` in ide/mcp passes, and Claude Code lists and calls the tools against a local stack
    - note: the adapter is the existing stdlib Python server (@ide/mcp/dia_mcp.py), so its check is `python3 -m unittest ide/mcp/test_dia_mcp.py`. That passes @ f34eece, including the comparison with the built-in schemas, and a stdio `tools/list` names the four tools. On 2026-12-20 Claude Code (2.1.345, `claude -p` with only this adapter in `--mcp-config`) connected to it against the local dev stack (web on port 3000, local Keycloak) with a personal IDE token, listed its 22 tools and called `test_targets` for `pizza` at `ff56907`; the answer named `rev_db80ead0457b46609288e76e73799804` and ranked routes and files.
    - proof: `python3 -m unittest test_dia_mcp` in ide/mcp, and a `claude -p` call of `test_targets` against the local stack @ 6526886

### Phase 4: front end and back end together

12. [x] T12 API mocks in front-end tests: MSW (`http.*`, `rest.*`), `jest.mock` and `vi.mock` of API client modules with `mockResolvedValue`, Playwright `page.route`, Cypress `cy.intercept`, axios-mock-adapter, and JSON fixtures a test imports; shapes only

    - files: @api/Python-Service/app/agent/plugins/languages/javascript/assertions.py @api/Python-Service/app/agent/plugins/languages/javascript/mocks.py
    - covers: spec#32, F7
    - done when: `... pytest tests/test_testguard_crossapp.py -k "msw or module_mock"` passes
    - note: mock records keep field names and JSON types, never values; `vi.mock`/`jest.mock` factories are recorded as `module_mock` with the client function (`src/api.ts#getOrder`) and reach their request through the UI map. JSON fixtures no test imports are listed as unused. `.cy.` files now count as tests.
    - proof: `pytest tests/test_testguard_crossapp.py -k "msw or module_mock"` @ 0e169b1

13. [x] T13 Pairing: consumer and provider through contract attachments, or an operator-set `consumes` link with path matching; the consumer window

    - files: @api/Python-Service/app/testguard/crossapp.py @api/Python-Service/app/api_contracts/store.py
    - covers: spec#33-34, spec#40, F6
    - done when: `... pytest tests/test_testguard_crossapp.py -k "pairing or window"` passes
    - note: links live in a new `project_links` table, with `GET/POST/DELETE /contracts/projects/{p}/links`; creating one needs operator rights on the consumer and read access to the provider. Contract pairing wins over a link. In T16, `path_matches` stopped letting an API prefix plus a parameter match an unrelated route (`/api/orders/{id}` against `/invoices`).
    - proof: `pytest tests/test_testguard_crossapp.py -k "pairing or window"` @ aab6d23

14. [x] T14 `mock_drift` against the contract and against recordings; `stale_mocks` in contract change events; warnings on mock lines in the VS Code extension

    - files: @api/Python-Service/app/testguard/crossapp.py @api/Python-Service/app/api_contracts/events.py @ide/vscode/src/diagnostics.ts
    - covers: spec#35-37
    - done when: `... pytest tests/test_testguard_crossapp.py -k "drift or stale"` passes and the extension test shows a warning on a stale MSW handler
    - note: `stale_mocks` is computed when a contract event's detail is read (`ContractService.event_detail`), not in `events.py`: the consumer's mocks are read from its newest indexed revision then, and revisions' tests are cached. It covers contract events only; a replay-only change has no consumer event to carry it. A mock missing fields is not drift; extra fields, other types and undocumented statuses are. The extension check is `npm test` in ide/vscode (`staleMockWarnings`), 14 passed.
    - proof: `pytest tests/test_testguard_crossapp.py -k "drift or stale"` @ 6e26409

15. [x] T15 Two-sided escalation of `expectation_changed`, with `other_side` in the finding and the gate effect

    - files: @api/Python-Service/app/testguard/crossapp.py @api/Python-Service/app/release/gate.py
    - covers: spec#18-19, spec#38-39
    - done when: `... pytest tests/test_testguard_crossapp.py -k escalation` passes
    - note: the old field comes from replay differences (body paths the base had) and from keys the old expected value names that the new one does not. A coordinated change is seen through consumer mocks that moved off the old field in the window; page snapshots that changed to match are not compared yet (known gap of clause 39).
    - proof: `pytest tests/test_testguard_crossapp.py -k escalation` @ 81e1d2e

16. [x] T16 Cross-app targets and tests to run: route weight from calling components and pages, fields the consumer's models read, consumer tests and page tests to run

    - files: @api/Python-Service/app/bootstrap/ranking.py @api/Python-Service/app/bootstrap/verify.py @api/Python-Service/app/agent_tools/testing.py
    - covers: spec#41-43
    - done when: `... pytest tests/test_testguard_crossapp.py -k targets` passes
    - note: callers add a `consumers` factor (weight 0.3) only when a front end is linked, so rankings of unlinked projects do not change. Fields read are traced reads plus the properties of the typed model a request names.
    - proof: `pytest tests/test_testguard_crossapp.py -k targets` @ 743736f

17. [x] T17 Recorded fixtures: MSW handler file and JSON fixtures from baseline recordings; `api_fixtures` tool, Python route, IDE route and MCP tool; access to both projects

    - files: @api/Python-Service/app/testguard/fixtures.py @api/Python-Service/app/agent_tools/testing.py @web/src/server/ideRoutes.ts @ide/mcp/
    - covers: spec#44-46
    - done when: `... pytest tests/test_testguard_crossapp.py -k fixtures` passes and a generated handler file runs in a sample React app's Vitest suite on the developer's machine
    - note: Python has no project access model, so `api_fixtures` is not offered to DIA's chat: it runs through the IDE route only, where the web server checks read access to the back end the result names before returning it. The MCP tool can write the files (`write_to`), refusing paths that leave the folder. Vitest check: a generated handler file, with a JSON and a CSV recording, served a fetch-based API module under Vitest 2 + MSW 2 (2 passed); a full React component render was not part of it.
    - proof: `pytest tests/test_testguard_crossapp.py -k fixtures` @ e87c4ea

### Phase 5: proof

18. [x] T18 Live check: an agent weakens tests in sample Laravel, Django and Express apps (a skip, a loosened assertion, a rewritten expected value with a real behavior change), and changes a response field in a back end paired with a React and a Vue front end; each finding appears, stale mocks are listed for both front ends, and the gate is `conditional` until accepted in the browser

    - files: @api/Python-Service/scripts/weakened_tests_live_check.py
    - note: the script passes @ b9a8bde, run in the `python-api` container (PHP 8.4, Python 3.12) with the apps set up on the host (Laravel 13 by composer, Django in a virtualenv, Express 5 by npm): every back end shows `test_skipped`, `assertion_loosened` and `expectation_changed` with `behavior_changed` from replaying both running versions; the contract event lists the stale MSW mock of the React and the Vue front end; a `coupon` expectation is escalated to `confirmed` naming both; the gate is `conditional` with 4 findings to accept on each back end, then `pass`. The PHP facts exporter cannot run on macOS (`RLIMIT_AS` in `preexec_fn`), hence the container. Acceptances were stored through `ReleaseStore.accept`, the store behind the browser's Accept button; On 2026-12-20 the browser leg ran against the local dev stack: the script's Laravel app was indexed as `orders-live` (base `2eee958`, candidate `accf155`, uploaded with `--index-now`); the gate page, opened by a signed-in operator with the base as baseline, started the regression check (`skipped` and `loosened` confirmed and needing acceptance; `expectation_changed` probable and advisory, as the stack has no replay of this app), showed `conditional`, and after both were accepted in the browser (stored through `POST /api/release/projects/orders-live/acceptances`, 14-day expiry) showed `pass`. Fixed on the way: a changed value counted as an old field; a second front end replaced the first in `other_side`; `not assertNotNull`. Known gap: React reads through `useState` are not traced by the UI map, so React is confirmed by its stale mock, not its reads.
    - covers: spec#5-21, spec#35-39
    - done when: the script prints the expected findings for every app
    - proof: `weakened_tests_live_check.py` in the `python-api` container, and acceptance in the browser's release gate for `orders-live` @ 3779ab0

## Acceptance Criteria

- Every signal has a fixture per runner where the signal fires, and one where a harmless edit (rename, reformat, an added assertion) does not.
- The same pair gives the same findings and finding ids twice.
- No tool, route or adapter call can accept or dismiss a finding.
- No test, mutation tool or project script runs inside the app.
- Mock shapes and findings hold field names and types, never recorded values; only `api_fixtures` carries values, and only for users with read access to both projects.

## Dependencies

- The legacy test bootstrapper (verification, ranking, reports) is merged first.
- Hazard: assertion helpers a project defines itself count as one assertion of unknown strength → loosening inside them is not seen; listed as a known gap.
- JavaScript handlers link to graph symbols through `RouteRecord.symbol` (bootstrapper T12 @ 07360c4), so `expectation_changed` reaches JavaScript routes through changed symbols like the other stacks.
- Hazard: the other side's newest ready revision may lag behind the one about to ship → findings name the revision they compared with.
- Hazard: request or mock addresses built at run time → listed as unresolved, never compared.

## Clarifications

- 2026-12-19: chosen after the bootstrapper: the weakened-test check and agent tools come before suite-health features.
- 2026-12-19: the user asked to use DIA's indexing of both front-end and back-end apps; phase 4 added (T12-T17) and the live check moved to T18.
- 2026-12-19: the four ADRs are accepted; implementation starts on `feature/agent-test-checks`, cut from `feature/legacy-test-bootstrapper`. The bootstrapper's `test_verification` and `test_priorities` tools (in `agent_tools/regression.py`) move into `agent_tools/testing.py` in T9; `test_targets` replaces `test_priorities`.
- 2026-12-20, Phase 3: Claude Code called the adapter's `test_targets` against the local stack with an IDE token. Phase 3 proven.
- 2026-12-20, Phase 5: the live check script passes, and the gate's findings were accepted in the browser on the local stack. Phase 5 proven; every task is proven.
- 2026-12-20, Phase 4: a consumer's regression check compares its mocks with each provider (`test_changes.cross_app.providers`); a provider's check escalates its changed expectations by each consumer (`cross_app.consumers`). No partner or no indexed revision is a stated skip. Phase 4 proven.
- 2026-12-19, Phase 1:
  - The JavaScript provider sits in `languages/javascript/assertions.py` and is served by the `typescript` language plugin, which covers JavaScript on this base.
  - Each runner's strictness order lives in its language plugin. `testguard/strength.py` holds only the shared scale (4 exact, 3 equal, 2 partial, 1 presence, 0 a project helper of unknown strength) and `loosened()`, so core code names no runner.
  - Assertions also carry `subject_digest` (what is checked) and `negated`, so an assertion can be followed to the same place across revisions. Tests also carry `end_line` and `marker_text`.
  - The capability returns two more record types: `TestFileGapRecord` (a test file that did not parse) and `CoverageIgnoreRecord` (exclusion comments in any file, not only tests).
  - The PHP facts exporter did not keep comments, so it now records `@codeCoverageIgnore` comments as `coverage_ignores`, and the schema is now `php-facts-5`. Stored `php-facts-4` facts are exported again on first use.
  - A Pest `->not->` matcher is recorded on its own, because `->not` is a property; it counts as a negated, presence-strength expectation.
