---
title: "Checks for Agent-Written Tests: Weakened Test Changes and Test Tools for Coding Agents"
status: draft
tags:
  - "api"
  - "regression"
  - "release"
  - "agent-tools"
---

## Purpose & Scope

Normative for two features that make DIA the independent check on tests that coding agents write. The **weakened-test check** compares the tests of two revisions and reports changes that make a failure go away: removed, skipped or focused tests, dropped or loosened assertions, rewritten expected values, new mocks of changed code, rewritten snapshots, coverage exclusions and lowered thresholds. The **test tools** let a coding agent ask what to test, see those findings, read the verdicts on its tests and upload the reports of its run.

It builds on the regression check (@.archcore/regression/regression-check.spec.md), the legacy test bootstrapper (@.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md) and the release gate (@.archcore/release/release-readiness-gate.spec.md). Dependents: the regression check view (a "Test changes" panel), the release gate panel and CI step, DIA's chat agent, and external coding agents through the MCP adapter.

Covered: the `test_assertions` capability for the `php`, `python` and `javascript` language plugins; matching tests across revisions; the ten signals; the `test_changes` report section; the release gate check `tests`; per-mutant survivors from mutation reports; the four tools; the IDE routes and the MCP adapter.

Not covered: running tests or mutation tools (the developer or their agent does), telling an agent's commit from a person's, uncommitted work, suite-wide health (flaky, slow and never-failing tests), pull-request comments (they need a GitHub token scope the app does not hold).

## Surface

- Capability `TEST_ASSERTIONS` (`test_assertions`) with `TestCaseRecord` in @api/Python-Service/app/agent/core/records.py [assumption: new]: `runner`, `file`, `test_id` (class and method, or describe path and title), `line`, `marker` (`skip`, `xfail`, `todo`, `focus` or none), `assertions` (each `kind`, `strength`, `expected_digest`, `expected_text` cut to 200 characters, `line`), `mocks` (target names), `body_digest`. Language plugins provide it: `python` from `ast` (pytest, unittest), `javascript` from Tree-sitter (Jest, Vitest, Mocha with chai, node:test, Playwright test), `php` from the calls the PHP facts exporter records (PHPUnit, Pest).
- Package @api/Python-Service/app/testguard/ [assumption: new]: `strength.py` (strictness order per runner), `config.py` (thresholds and snapshot paths), `compare.py` (matching and signals), `service.py`.
- Regression report section `test_changes`: `findings[]` (`signal`, `confidence`, `file`, `test_id`, `line`, `before`, `after`, `reaches[]`, `behavior_changed`), `gaps[]`, `counts`.
- Release gate: check `tests` owning category `test_integrity` in @api/Python-Service/app/release/gate.py.
- Mutation summaries gain `survivors[]` (`file`, `line`, `mutator`, `replacement` cut to 120 characters), at most 200, in @api/Python-Service/app/bootstrap/reports.py.
- Python routes: `GET /projects/{p}/regression-checks/{c}/test-changes`; `GET /projects/{p}/test-targets?revision_id=&base_revision_id=`.
- Tools in @api/Python-Service/app/agent_tools/testing.py [assumption: new]: `test_targets`, `test_changes`, `test_verification` (read only), `upload_test_report` (side effecting); workflows `chat`, `code_refactor`.
- IDE routes in @web/src/server/ideRoutes.ts: `GET /api/ide/projects/:projectId/test-targets?commit=&base=`, `GET …/test-changes?commit=&base=`, `GET …/regression-checks/:checkId/verification`, `POST …/regression-checks/:checkId/reports`.
- MCP adapter @ide/mcp/ [assumption: new]: a stdio MCP server exposing the four tools over the IDE routes, configured by `DIA_URL` and `DIA_TOKEN`.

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

### Release gate

17. WHEN the gate reads a report with `test_changes`, the gate service MUST add one `test_integrity` finding per weakened-test finding.
18. WHEN the finding's signal is `test_removed`, `test_skipped`, `test_focused`, `assertions_dropped`, `assertion_loosened` or `threshold_lowered`, the gate service MUST give it effect `needs_acceptance`.
19. WHEN the finding is `expectation_changed` with `behavior_changed`, the gate service MUST give it effect `needs_acceptance`; other `probable` signals and `coverage_excluded` MUST be `advisory`.
20. WHEN the gate builds a `test_integrity` finding, the gate service MUST key its acceptance by signal, file and `test_id`.
21. WHEN a request to accept a finding comes with an IDE, CI or agent token, the gate service MUST refuse it.

### Tools

22. WHEN `test_targets` is called, the tool MUST return ranked targets with reasons: risky routes and files without test reach, changed lines without coverage, surviving mutants with file, line and mutator, and the existing tests to run.
23. WHEN a target route has a recorded baseline, `test_targets` MUST say where its characterization tests can be downloaded instead of returning recorded responses.
24. WHEN `test_changes` is called for a pair with a finished check, the tool MUST return that check's `test_changes` findings and gaps.
25. WHEN `test_verification` is called, the tool MUST return the verification verdicts, change coverage and the mutation score on changed lines.
26. WHEN `upload_test_report` is called in DIA's chat, the agent runtime MUST wait for the user's approval before storing the report.
27. WHEN a report upload arrives through `/api/ide`, the web server MUST accept it only with a personal token of a project operator.
28. WHEN a tool is called through `/api/ide`, the web server MUST authenticate the token and re-check project read access.
29. WHEN a tool answers, it MUST name the project, the commit or revision, and the check it answered for.
30. WHEN the MCP adapter starts, it MUST list the four tools with the same input schemas as the built-in tools and forward each call to the matching IDE route.
31. WHEN a mutation report holds per-mutant data, the parser MUST keep up to 200 survivors with file, line, mutator and replacement text.

## Constraints & Invariants

- The app MUST NOT build, start or execute project code, tests or mutation tools (@.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md).
- Findings come from structure only, never from a model (@.archcore/agent-test-checks/weakened-tests-are-found-by-comparing-test-structure.adr.md).
- Only a person accepts a finding (@.archcore/agent-test-checks/weakened-test-findings-need-a-person-in-the-release-gate.adr.md).
- External agents reach the tools through the MCP adapter over `/api/ide` (@.archcore/agent-test-checks/coding-agents-reach-dia-through-an-mcp-adapter-over-the-ide-api.adr.md).
- Commit authors are not read or stored.
- Core modules never branch on framework names; assertion knowledge stays in language plugins.
- Tool answers carry no recorded response bodies and no report files.

## Failure Behavior

1. IF a revision has no `test_assertions` provider for its language, THEN `test_changes` MUST list the language as a gap.
2. IF a commit is not indexed, THEN every tool MUST answer `not_indexed` with the commit.
3. IF the check for a pair is still running, THEN `test_changes` and `test_verification` MUST answer with its state and check id.
4. IF a mutation report has totals only (mutmut), THEN `test_targets` MUST say survivors are not available from that tool.
5. IF the MCP adapter cannot reach `DIA_URL` or the token is refused, THEN it MUST return the HTTP status and the web server's detail to the agent.

## Conformance

Check map (`docker compose run --rm --no-deps python-api python -m pytest tests/<file> -k <name>`):

- 1-4: test_test_assertions.py: python, javascript, php, gaps, moves
- 5-16: test_testguard.py: one test per signal, with a base and candidate fixture per runner
- 17-21: test_release_gate.py -k test_integrity
- 22-26, 29, 31: test_agent_testing_tools.py
- 27-28: web/tests/ideRoutes.test.ts (test tools)
- 30, F5: ide/mcp/test/adapter.test.ts

## Clarifications

- 2026-12-19: the user asked how DIA can help now that coding agents write tests easily, and chose the weakened-test check and agent tools as the next features.
