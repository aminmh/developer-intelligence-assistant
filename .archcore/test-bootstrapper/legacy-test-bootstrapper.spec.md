---
title: "Legacy Test Bootstrapper: Where to Test First, Tests for Every Stack, and Checking Them"
status: accepted
tags:
  - "api"
  - "regression"
  - "code-quality"
  - "frontend"
---

## Purpose & Scope

Normative for the legacy test bootstrapper: help a developer put tests around an app that has none, so they can change it safely. It extends the regression check (@.archcore/regression/regression-check.spec.md), which records a baseline over HTTP, replays it and writes characterization tests, with three parts: a ranked answer to "where do I test first", characterization support for PHP, Python and JavaScript apps (back ends and front ends), and a check of generated tests from the reports the developer's own run writes. Dependents: the "Tests" tab of Code Quality (where to test first, verify the tests), the "Regression check" tab (test downloads), the `/test-priorities` and `/reports` routes.

Covered: ranking routes, pages and files by risk; framework capabilities for Laravel, Symfony, Django, Flask, FastAPI, Express, NestJS, Next.js and the Angular, React and Vue front ends; Playwright page tests; parsing uploaded JUnit, coverage and mutation reports; per-test verdicts; change coverage; existing tests to run for a change.

Not covered: running tests or mutation tools (the developer does), pulling reports from CI, a pull-request trigger, tests derived from Sentry request data (imports keep no payloads; @.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md).

## Surface

- Package @api/Python-Service/app/bootstrap/: `complexity`, `churn`, `ranking`, `reports`, `verify`, `service`, `http`.
- Routes: `GET /projects/{id}/test-priorities?revision_id=`; `POST|GET /projects/{id}/regression-checks/{check}/reports`; `DELETE …/reports/{report}`; `GET …/verification`. Web proxy in @web/src/server/regressionRoutes.ts; UI @web/src/components/regression/TestPriorities.vue, shown by @web/src/components/regression/TestsView.vue, and VerificationPanel.vue, shown under Replay & tests of the regression report on the same tab.
- Agent tools `test_targets` (which replaced `test_priorities`) and `test_verification` (read-only, chat and code_refactor) in @api/Python-Service/app/agent_tools/testing.py, beside the other test tools of @.archcore/agent-test-checks/agent-written-test-checks.spec.md.
- Language plugins: `python` (@api/Python-Service/app/agent/plugins/languages/python/) and `typescript` (@api/Python-Service/app/agent/plugins/languages/typescript/, covering JavaScript too) with `TEST_CONVENTIONS` and `INSTALLED_PACKAGES`; helpers the JavaScript framework plugins share under @api/Python-Service/app/agent/plugins/languages/javascript/; facts from @api/Python-Service/app/agent/core/python_facts.py and js_facts.py.
- Framework plugins with `ROUTE_ANALYSIS`, `RUN_HINTS`, `PROBE_HINTS`, `CHARACTERIZATION_TESTS`: django, flask, fastapi, express, nestjs, nextjs; Symfony gains `RUN_HINTS` and `PROBE_HINTS`. `RouteRecord.symbol` carries the code graph's name for a handler when it differs from the display `handler` (the JavaScript plugins); `backend_routes` links routes with it.
- New capability `PAGE_ROUTES` with `PageRecord` (framework, path, component, file, line, params, origin: the dev server's default address), provided by the angular, react and vue plugins through the UI map.
- Page tests: @api/Python-Service/app/regression/pages.py, a `page_tests` file in the regression test bundle.
- Store: table `regression_reports` in the regression store (summaries only).

## Normative Behavior

1. WHEN priorities are requested for a revision, the bootstrapper MUST rank every route from `ROUTE_ANALYSIS` and every page from `PAGE_ROUTES` of that revision.
2. WHEN a route is ranked, the bootstrapper MUST resolve its handler to a revision file and function from the record's handler name, falling back to the file that declares the route.
3. WHEN the revision has stored Git history, the bootstrapper MUST count per file the commits that touched it, without reading or keeping author names or emails.
4. WHEN Sentry is connected, the bootstrapper MUST count per file the events of issues whose in-app frames point at it, and use them only for ranking.
5. WHEN a factor is unavailable, the bootstrapper MUST leave it out of the risk, renormalize the remaining weights, and name the missing factor in `notes`.
6. WHEN a test of the project reaches a route by path or imports its handler file, the bootstrapper MUST list that test in `tested_by` and cut the route's priority to a third of its risk; every row MUST carry its reasons in words.
7. WHEN a Python or JavaScript project is checked, its framework plugin MUST provide routes, a run checklist, probe hints and a characterization template, read without importing or running project code.
8. WHEN a characterization template is provided, its verified range MUST name only versions a real run passed on: generated tests passed on a recorded base app and failed after one response changed.
9. WHEN a test bundle is built and the base revision has `PAGE_ROUTES`, the bundle MUST include a Playwright file that opens each page without parameters, up to 50 pages, and compares its accessibility tree and page errors with snapshots recorded on the base version; pages past the limit MUST be listed under "Not covered".
10. WHEN a page has route parameters, the bundle MUST list it under "Not covered" with the parameters a test needs.
11. WHEN tests from the Python, JavaScript or Symfony templates send requests, they MUST send the Accept header replay sent, not follow redirects, and treat server errors as responses, so the base version answers as it did during the baseline.
12. WHEN a report is uploaded, the bootstrapper MUST detect or check its format (JUnit, Cobertura, Clover, lcov, mutation JSON), require a role (`base` or `candidate`), and store a parsed summary, never the raw file.
13. WHEN a JUnit report is uploaded, the bootstrapper MUST treat a test as generated when its class or file carries the bundle name, or its suite does when the runner reports neither.
14. WHEN a generated test has no base result, its verdict MUST be `unverified`.
15. WHEN a generated test failed on every base run, its verdict MUST be `wrong_on_base`; WHEN it passed on some and failed on others, `flaky`.
16. WHEN a generated test passed on every base run, its verdict MUST be `stable` after two or more runs and `passed_once` after one.
17. WHEN a passing test failed on the candidate's latest run, the bootstrapper MUST mark it `behavior_changed`.
18. WHEN a mutation report is uploaded, the bootstrapper MUST report its score and the files with most surviving mutants.
19. WHEN verification is requested for a finished check, the bootstrapper MUST compute the candidate's changed lines against the base revision for up to 300 files, files named in the uploaded coverage and mutation reports first; past the limit it MUST say so in `notes` and list the other changed files without line counts.
20. WHEN a candidate coverage report exists, the bootstrapper MUST report how many changed executable lines it marks as run, per file and in total, listing changed files the report does not mention.
21. WHEN verification is requested, the bootstrapper MUST list existing tests to run for the change: the impact walk's tests, tests whose paths reach a changed route, and tests that import a changed file, each with why.
22. WHEN no report is uploaded, verification MUST say which report to upload first.

## Constraints & Invariants

- The app MUST NOT build, start or execute project code, tests or mutation tools (@.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md); reports come from the developer (@.archcore/test-bootstrapper/generated-tests-are-checked-from-reports-the-developer-uploads.adr.md).
- Python facts come from the standard `ast` parser (@.archcore/test-bootstrapper/python-facts-come-from-the-standard-ast-parser.adr.md); JavaScript and TypeScript facts from Tree-sitter (@.archcore/test-bootstrapper/javascript-facts-come-from-tree-sitter.adr.md).
- JavaScript back-end tests use `node:test` and `fetch` against the running app (@.archcore/test-bootstrapper/javascript-tests-call-the-running-app.adr.md); front ends get Playwright page tests (@.archcore/test-bootstrapper/front-ends-get-page-tests-not-http-replay.adr.md).
- Ranking factors and weights: @.archcore/test-bootstrapper/test-priorities-rank-git-churn-complexity-errors-and-reach.adr.md.
- Reports: 10 MB each, 50 per check, XML without DOCTYPE or entities, failure messages cut to 300 characters, deleted with their check.
- Core modules never branch on framework names; framework knowledge stays in plugins.

## Failure Behavior

1. IF the revision is not indexed or its archive is gone, THEN priorities MUST be refused with the reason.
2. IF the stored Git history cannot be read, THEN priorities MUST still be returned without churn and say why.
3. IF a report's format is not recognized or it holds entities, THEN the upload MUST be refused with the formats accepted.
4. IF the check is not finished, THEN verification MUST be refused.
5. IF the two revisions' sources cannot be read, THEN verification MUST still return verdicts and say change coverage is left out.

## Conformance

Check map (`docker compose run --rm --no-deps python-api python -m pytest tests/<file> -k <name>`):

- 1-6, F2: test_bootstrapper.py: ranking, handler_files, missing_factors, git_history, priorities
- 7: test_python_framework_plugins.py, test_javascript_framework_plugins.py, test_bootstrapper.py::test_symfony_gets_a_run_checklist
- 8: test_python_framework_plugins.py::test_templates_carry_the_versions; live runs: scripts/python_templates_live_check.py, scripts/javascript_templates_live_check.py
- 9-10: test_javascript_framework_plugins.py: pages_get_a_playwright_file, first_fifty_pages, dev_server
- 11: test_javascript_framework_plugins.py::test_node_test_files_name_their_block
- 12-18, F3: test_bootstrapper.py: report_formats, refused, verdicts
- 19-22, F4: test_bootstrapper.py: change_coverage, past_the_limit, tests_to_run, uploads_are_validated
- Web proxy: web/tests/regressionRoutes.test.ts (test priorities, reports)

## Clarifications

- 2026-12-31: verification also returns a comparison of every test across both versions, a result and next steps (@.archcore/test-bootstrapper/test-readiness.spec.md). The match between a test and a file (clauses 1 and 21) now follows PHP class names and Python names imported from a module; before, it missed both.
- 2026-12-19: the user asked for the whole feature for PHP, JavaScript and Python. Choices: JavaScript covers Express, NestJS, Next.js API routes and front ends; Sentry feeds ranking only; change frequency comes from Git history.
- 2026-12-24: where to test first and verify the tests moved from the Regression check tab to the Tests tab, at the user's request.
- 2026-12-25: accepted at the review of the Tests tab. That review found two gaps, fixed with it: changes over 300 files were cut without a note, and the dev server ports sat in the core instead of the front-end plugin.
- 2026-12-30: the regression check moved onto the Tests tab, at the user's request. Verify the tests now sits next to the test download, under Replay & tests.
- 2026-12-31: the user found mutation testing missing from the page. Verify the tests now always shows it (@web/src/components/regression/MutationTesting.vue): how to get a report, and the survivors on changed lines. Survivors of a base run are not matched to the change, because their line numbers belong to the base version.
