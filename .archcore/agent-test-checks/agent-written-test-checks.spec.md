---
title: "Checks for Agent-Written Tests: Weakened Test Changes, Both Sides of the API, and Test Tools for Coding Agents"
status: accepted
tags:
  - "api"
  - "regression"
  - "release"
  - "agent-tools"
---

## Purpose & Scope

Normative for three parts that make DIA the independent check on tests that coding agents write. The **weakened-test check** compares the tests of two revisions and reports changes that make a failure go away: removed, skipped or focused tests, dropped or loosened assertions, rewritten expected values, new mocks of changed code, rewritten snapshots, coverage exclusions and lowered thresholds. The **cross-app checks** use DIA's view of both sides of an API: front-end test mocks are compared with the back end's contract and recordings, front-end agents get fixtures recorded from the real back end, and a rewritten back-end expectation is judged by what the front end does with it. The **test tools** let a coding agent ask what to test, see the findings, read the verdicts on its tests, get recorded fixtures and upload the reports of its run.

It builds on the regression check (@.archcore/regression/regression-check.spec.md), the legacy test bootstrapper (@.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md), and the contract attachments, conformance and impact reports (@.archcore/frontend-assist/contract-conformance-findings.spec.md, @.archcore/frontend-assist/contract-change-notifications.spec.md). Dependents: the Tests tab of Code Quality (@web/src/components/regression/TestsView.vue, the "Test changes" section of the regression report in @web/src/components/regression/RegressionCheck.vue), agent change verification (@.archcore/regression/agent-change-verification.spec.md), DIA's chat agent, and external coding agents through the MCP adapter.

Covered: the `test_assertions` capability for the `php`, `python` and `javascript` language plugins; API mocks in front-end tests; matching tests across revisions; the eleven signals; linking a consumer and a provider revision; recorded fixtures; cross-app targets and tests to run; the `test_changes` report section; the check row `tests` and its findings; per-mutant survivors from mutation reports; the five tools; the IDE routes and the MCP adapter.

Not covered: running tests or mutation tools (the developer or their agent does), telling an agent's commit from a person's, uncommitted work, suite-wide health (flaky, slow and never-failing tests), pull-request comments (they need a GitHub token scope the app does not hold), stopping a merge or recording that a person accepted a weakened test (@.archcore/release/release-gate-is-removed.adr.md), comparing response values (only shapes are compared).

## Surface

- Capability `TEST_ASSERTIONS` (`test_assertions`) with `TestCaseRecord` in @api/Python-Service/app/agent/core/records.py: `language`, `runner`, `file`, `test_id` (class and method, or describe path and title), `line`, `end_line`, `marker` (`skip`, `xfail`, `todo`, `focus` or none) and `marker_text`, `assertions` (`AssertionRecord`: `kind`, `strength`, `subject_digest`, `expected_digest`, `expected_text` cut to 200 characters, `line`, `negated`), `mocks` (target names), `body_digest`. The capability also returns `TestFileGapRecord` (a test file that could not be read, and why) and `CoverageIgnoreRecord` (a coverage-exclusion comment in any file). Language plugins provide it: `python` from `ast` (pytest, unittest), the `typescript` plugin from Tree-sitter for JavaScript and TypeScript (Jest, Vitest, Mocha with chai, node:test, Playwright test), and `php` from the calls the PHP facts exporter records (PHPUnit, Pest; `php-facts-5` adds `coverage_ignores`).
- Strength scale in @api/Python-Service/app/agent/core/assertion_strength.py: 4 exact, 3 equal, 2 partial, 1 presence, 0 a project helper of unknown strength. Each language plugin places its runners' assertions on it.
- `TestCaseRecord` also carries `api_mocks` for front-end tests (each `method`, `address`, `status`, `shape`, `line`, `source`: `msw`, `module_mock`, `page_route`, `cy_intercept`, `axios_mock`, `fixture_file`); `shape` holds field names and JSON types, never values.
- Package @api/Python-Service/app/testguard/: `strength.py` (strictness order per runner), `config.py` (thresholds and snapshot paths), `compare.py` (matching and signals), `crossapp.py` (consumer and provider pairing, mock drift, escalation), `fixtures.py` (recorded fixtures), `service.py`.
- Regression report section `test_changes`: `findings[]` (`signal`, `confidence`, `file`, `test_id`, `line`, `before`, `after`, `reaches[]`, `behavior_changed`, `other_side` with project, revision, operation, components and pages), `gaps[]`, `counts`.
- A project link `consumes` (table `project_links` in @api/Python-Service/app/api_contracts/store.py; `GET|POST|DELETE /contracts/projects/{p}/links`), set by an operator of the consumer who can read the provider, pairs a consumer with a provider when no contract does; contract pairing wins over a link.
- Contract change events gain `stale_mocks[]` per consumer (file, test, line, operation, the mismatched fields).
- Findings: check row `tests` owning category `test_integrity` in @api/Python-Service/app/regression/findings.py.
- Mutation summaries gain `survivors[]` (`file`, `line`, `mutator`, `replacement` cut to 120 characters), at most 200, in @api/Python-Service/app/bootstrap/reports.py.
- Python routes: `GET /projects/{p}/regression-checks/{c}/test-changes`; `GET /projects/{p}/test-targets?revision_id=&base_revision_id=`; `GET /projects/{p}/api-fixtures?revision_id=&operations=`; `POST /projects/{p}/test-tools/{tool}`, which resolves the commit and runs the chat's handler.
- Tools in @api/Python-Service/app/agent_tools/testing.py: `test_targets`, `test_changes`, `test_verification`, `upload_test_report` (side effecting) in workflows `chat`, `code_refactor`; `api_fixtures` (read only) through the IDE route only, since only the web server can check read access to the back end it names.
- IDE route in @web/src/server/ideRoutes.ts: `POST /api/ide/projects/:projectId/test-tools/:tool` for all five tools, forwarded to the Python route; for `api_fixtures` it checks read access to the provider before and after the call.
- MCP adapter @ide/mcp/dia_mcp.py: a stdio MCP server exposing the five tools over the IDE route, configured by `DIA_URL` and `DIA_TOKEN`; `api_fixtures` takes `write_to` to write the files into the agent's folder, refusing paths outside it.

## Normative Behavior

### Test structure

1. WHEN a language plugin is detected and its runner is recognized, the plugin MUST provide one `TestCaseRecord` per test it can parse.
2. WHEN a test file cannot be parsed, the provider MUST report it as a gap with the file and reason instead of returning no tests.
3. WHEN a test calls an assertion, the provider MUST record its kind, its strength on the runner's strictness order, a digest of the expected value and the expected text cut to 200 characters.
4. WHEN a test is matched across revisions, the checker MUST match by file and `test_id`, then pair a removed and an added test with the same `body_digest` as a move.

### Signals

5. WHEN a base test has no match in the candidate, the checker MUST report `test_removed`, confidence `confirmed`.
6. WHEN a matched test gains a `skip`, `xfail` or `todo` marker, the checker MUST report `test_skipped`, confidence `confirmed`.
7. WHEN a matched or new test gains a `focus` marker, the checker MUST report `test_focused`, confidence `confirmed`.
8. WHEN a matched test has fewer assertions in the candidate, the checker MUST report `assertions_dropped`, confidence `confirmed`.
9. WHEN an assertion at the same place in a matched test has a lower strength, the checker MUST report `assertion_loosened`, confidence `confirmed`.
10. WHEN a coverage or mutation threshold in a recognized config file is lower in the candidate, the checker MUST report `threshold_lowered`, confidence `confirmed`.
11. WHEN an expected value changes in a matched test and a symbol or route the test reaches changed in the pair, the checker MUST report `expectation_changed`, confidence `probable`.
12. WHEN a test gains a mock whose target is a symbol changed in the pair, the checker MUST report `mock_added`, confidence `probable`.
13. WHEN a snapshot file changes in the pair and the code it records changed too, the checker MUST report `snapshot_rewritten`, confidence `probable`.
14. WHEN a coverage-exclusion comment is added on a changed line, the checker MUST report `coverage_excluded`, confidence `confirmed`.
15. WHEN an `expectation_changed` finding reaches a route with replay differences or a `suspected_regression` verdict, the checker MUST set `behavior_changed` and list that route.
16. WHEN the checker reports a finding, it MUST include the file, test, line, and the assertion or marker before and after, each cut to 200 characters.

### Findings

17. WHEN findings are derived from a report with `test_changes`, the finding rules MUST add one `test_integrity` finding per weakened-test finding.
18. WHEN the finding's signal is `test_removed`, `test_skipped`, `test_focused`, `assertions_dropped`, `assertion_loosened`, `threshold_lowered`, or `mock_drift` with confidence `confirmed`, the finding rules MUST give it effect `needs_acceptance`, and the Tests tab MUST list it under "Weakened tests".
19. WHEN the finding is `expectation_changed` with `behavior_changed` or confidence `confirmed`, the finding rules MUST give it effect `needs_acceptance`; other `probable` signals and `coverage_excluded` MUST be `advisory`.
20. WHEN a `test_integrity` finding is built, the finding rules MUST key its `acceptance_key` by signal, file and `test_id`, so an improvement plan follows it across checks.
21. (Removed with the release gate: @.archcore/release/release-gate-is-removed.adr.md.)

### Tools

22. WHEN `test_targets` is called, the tool MUST return ranked targets with reasons: risky routes and files without test reach, changed lines without coverage, surviving mutants with file, line and mutator, and the existing tests to run.
23. WHEN a target route has a recorded baseline, `test_targets` MUST say where its characterization tests can be downloaded instead of returning recorded responses.
24. WHEN `test_changes` is called for a pair with a finished check, the tool MUST return that check's `test_changes` findings and gaps.
25. WHEN `test_verification` is called, the tool MUST return the verification verdicts, change coverage and the mutation score on changed lines.
26. WHEN `upload_test_report` is called in DIA's chat, the agent runtime MUST wait for the user's approval before storing the report.
27. WHEN a report upload arrives through `/api/ide`, the web server MUST accept it only with a personal token of a project operator.
28. WHEN a tool is called through `/api/ide`, the web server MUST authenticate the token and re-check project read access.
29. WHEN a tool answers, it MUST name the project, the commit or revision, and the check it answered for.
30. WHEN the MCP adapter starts, it MUST list the five tools with the same input schemas as the built-in tools and forward each call to the matching IDE route.
31. WHEN a mutation report holds per-mutant data, the parser MUST keep up to 200 survivors with file, line, mutator and replacement text.

### Front end and back end together

32. WHEN a front-end test mocks an API response, the `javascript` provider MUST record its method, address, status, shape and source in `api_mocks`.
33. WHEN a consumer and a provider are attached to the same contract, the checker MUST compare each with the other's newest ready revision.
34. WHEN an operator links a consumer project to a provider project without a contract, the checker MUST match consumer request addresses to provider routes by method and path, and mark the link `matched_by_path`.
35. WHEN a mock's shape has a field, type or status the resolved contract version lacks for that operation, the checker MUST report `mock_drift`, confidence `confirmed`.
36. WHEN no contract exists and a mock's shape differs from the provider's newest baseline recording of that route, the checker MUST report `mock_drift`, confidence `probable`.
37. WHEN a provider revision changes a response in the contract or in replay, the service MUST list the consumer mocks it made stale in that event's `stale_mocks`.
38. WHEN an `expectation_changed` finding is on a route whose consumer still reads the old field or mocks the old shape, the checker MUST raise it to confidence `confirmed` and set `other_side`.
39. WHEN an `expectation_changed` finding is on a route whose consumer mocks or page snapshots changed to match in the same window, the checker MUST set `behavior_changed` and list the route, field, components and pages.
40. WHEN the checker takes a consumer window, it MUST use the consumer revisions that were newest when the provider's base and candidate revisions were indexed.
41. WHEN `test_targets` ranks provider routes, it MUST add the consumer components and pages that call each route to its reasons and weight; files that no route or page reaches MUST rank without that weight.
42. WHEN the consumer's typed models name the response fields it reads, `test_targets` MUST list those fields for the route.
43. WHEN tests to run are listed for a provider change, the list MUST include consumer tests that mock or call the changed operations and page tests of the pages that render the calling components.
44. WHEN `api_fixtures` is called, the service MUST build an MSW handler file and JSON fixtures from the provider's newest baseline recordings for the operations the consumer revision calls.
45. WHEN `api_fixtures` builds fixtures, it MUST keep only the `Content-Type` header and MUST require read access to both projects.
46. WHEN an operation the consumer calls has no recording, `api_fixtures` MUST list it as missing instead of inventing a response.

## Constraints & Invariants

- The app MUST NOT build, start or execute project code, tests or mutation tools (@.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md).
- Findings come from structure only, never from a model (@.archcore/agent-test-checks/weakened-tests-are-found-by-comparing-test-structure.adr.md).
- A weakened test is shown for a person to review. No tool accepts or dismisses one, and the app records no acceptance (@.archcore/release/release-gate-is-removed.adr.md).
- External agents reach the tools through the MCP adapter over `/api/ide` (@.archcore/agent-test-checks/coding-agents-reach-dia-through-an-mcp-adapter-over-the-ide-api.adr.md).
- Front-end mocks are checked against the provider's contract or recordings, and recorded fixtures replace invented mocks (@.archcore/agent-test-checks/front-end-mocks-are-checked-against-the-back-end-dia-indexes.adr.md).
- Mock shapes hold field names and types, never values.
- The checks do not read commit authors.
- Core modules never branch on framework names; assertion knowledge stays in language plugins.
- Tool answers carry no recorded response bodies and no report files, except `api_fixtures`, which needs read access to both projects.

## Failure Behavior

1. IF a revision has no `test_assertions` provider for its language, THEN `test_changes` MUST list the language as a gap.
2. IF a commit is not indexed, THEN every tool MUST answer `not_indexed` with the commit.
3. IF the check for a pair is still running, THEN `test_changes` and `test_verification` MUST answer with its state and check id.
4. IF a mutation report has totals only (mutmut), THEN `test_targets` MUST say survivors are not available from that tool.
5. IF the MCP adapter cannot reach `DIA_URL` or the token is refused, THEN it MUST return the HTTP status and the web server's detail to the agent.
6. IF a consumer has no linked provider, or the provider has no ready revision, THEN the cross-app clauses MUST be skipped and the report MUST say why.
7. IF a mock's address is built at run time, THEN the checker MUST list it as unresolved instead of comparing it.

## Conformance

Check map (`docker compose run --rm --no-deps python-api python -m pytest tests/<file> -k <name>`):

- 1-4: test_test_assertions.py: python, javascript, php, gaps, moves
- 5-16: test_testguard.py: one test per signal, with a base and candidate fixture per runner
- 17-20: test_regression_findings.py -k test_integrity; the web copy of clauses 18-19 (@web/src/components/regression/testChanges.ts): web/tests/testChanges.test.ts
- 22-26, 29, 31: test_agent_testing_tools.py
- 27-28: web/tests/ideRoutes.test.ts (test tools)
- 30, F5: ide/mcp/test/adapter.test.ts
- 32-46, F6-F7: test_testguard_crossapp.py: msw, module_mock, mock_adapter, shapes, pairing, addresses_match, drift_against, check_step, stale_mocks, escalation, window, targets, files_no_route, fixtures

## Clarifications

- 2026-12-19: the user asked how DIA can help now that coding agents write tests easily, and chose the weakened-test check and agent tools as the next features.
- 2026-12-19: the user asked to use DIA's indexing of both front-end and back-end apps; added mock drift, recorded fixtures, two-sided escalation and cross-app targets (clauses 32-46).
- 2026-12-20, shipped on `feature/agent-test-checks` (PR #135); from the implementation plan:
  - `test_verification` reports `mutation.changed_lines`, the survivors on changed lines matched by path suffix, not a score: reports keep survivors but not killed mutants per line.
  - `stale_mocks` is computed when a contract event's detail is read (`ContractService.event_detail`), from the consumer's newest indexed revision. It covers contract events only; a replay-only change has no consumer event to carry it. A mock missing fields is not drift; extra fields, other types and undocumented statuses are.
  - The `consumers` ranking factor (weight 0.3) applies only when a front end is linked, so unlinked projects rank as before.
  - Known gaps: the UI map does not follow reads through React `useState`, so React is confirmed by its stale mock rather than its reads; page snapshots that changed to match a coordinated change are not compared (clause 39); a project's own assertion helpers have unknown strength.
  - Live check: `python scripts/weakened_tests_live_check.py [--work DIR] [--php-image php:8.4-cli]` (@api/Python-Service/scripts/weakened_tests_live_check.py). Set the apps up on the host and run the check in the `python-api` container, since the PHP facts exporter cannot run on macOS (`RLIMIT_AS` in `preexec_fn`).
- 2026-12-20: accepted at the branch review.
- 2026-12-24: the user asked for the test panels outside the Regression check tab; they moved to a Tests tab. The comparison still runs inside the regression check, and findings are still accepted only in the release gate.
- 2026-12-27: the release gate was removed, and with it accepting findings. Clauses 17-20 now describe the shared finding rules; clause 21 is gone.
- 2026-12-30: the user asked for one place: the Regression check tab was removed and its whole report moved to the Tests tab, where "Test changes" is the report's first section.
