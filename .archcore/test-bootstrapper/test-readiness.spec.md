---
title: "Test Readiness: Do Tests Cover This Code, Before and After a Change"
status: accepted
tags:
  - "agent-tools"
  - "regression"
surface: behavior
---

## Purpose & Scope

A passing test suite says nothing about a change unless a test runs the changed code and checks what it does. This feature answers two questions: do tests cover the code that is about to change, and what is still unchecked after it changed.

Covered: the tool `test_readiness`, the comparison of any test across both versions, the result and next steps of a check, the Tests tab panel, and the optional pre-edit hook. Not covered: running tests, starting a replay, or proving that a change is safe.

## Surface

- @api/Python-Service/app/bootstrap/readiness.py: `before`, `outcome`. @api/Python-Service/app/bootstrap/verify.py: `compare_tests`, `removed_unverified`. @api/Python-Service/app/bootstrap/ranking.py: `names_file`. @api/Python-Service/app/bootstrap/links.py: `SourceLinks`, the walk that follows imports. @api/Python-Service/app/bootstrap/app_reports.py: reports of several apps.
- Capability `SOURCE_LINKS` with `SourceLinkRecord`: what each file loads and what each function, class and method uses. Provided by the `python` (@api/Python-Service/app/agent/plugins/languages/python/links.py) and `typescript` (@api/Python-Service/app/agent/plugins/languages/javascript/links.py) language plugins. PHP needs none: its call graph has cross-file references.
- Tool `test_readiness` (read only) in @api/Python-Service/app/agent_tools/testing.py: `paths`, `symbols`, `reports` before a change; `check_id` or `base_revision_id` after it. The MCP adapter @ide/mcp/dia_mcp.py adds `report_paths`.
- `GET /projects/{id}/regression-checks/{check}/verification` also returns `comparison`, `result`, `reasons`, `unverified`, `next_steps`.
- @web/src/components/regression/NextSteps.vue on the Tests tab; needs the module `test-checks`.
- `pre-edit` mode of @ide/mcp/hooks/dia_hooks.py.

## Normative Behavior

Before a change:

1. WHEN paths or symbols are given, the tool MUST answer `tested`, `no_tests_found` or `unknown` for each file or symbol, with the test files and why.
2. WHEN several files are given, the service MUST walk the call graph for each one separately, so a test counts for every file it reaches.
3. WHEN no test is found and any source was missing, partial or cut, the service MUST answer `unknown` with the reason.
4. WHEN no tests are found, the tool MUST return the developer's question "Do you want to write tests for this first?" as a step for the developer.
5. WHEN reports are passed, the service MUST return missed lines and surviving mutants per planned file and MUST NOT store the reports.
6. WHEN a path is not in the commit, the service MUST list it as new code, whose tests come from the developer's intent.

Following imports, before and after a change:

16. WHEN a test's code leads to a file or symbol through other files or a route's handler, the service MUST count that test and name the files between.
17. WHEN a test only loads the code, or replaces it with a mock, the service MUST answer `unknown` and name that test.
18. WHEN an import in the code that tests load cannot be followed, the service MUST NOT answer `no_tests_found` for that language.
19. WHEN a coverage report shows lines inside a function as run, the service MUST answer `tested`; lines that run on import MUST NOT count.
20. WHEN a symbol is given, the service MUST accept `.`, `::`, `\` and `/` between its parts, and a class name for all its methods.
21. WHEN a file is in no app folder, the service MUST answer `unknown` before a change and `not_verified` after it.

Several apps in one repository (@.archcore/regression/changed-apps-are-read.adr.md):

22. WHEN planned or changed files are in several apps, the service MUST read each of those apps, up to 8.
23. WHEN a file or route is judged by imports or routes, the service MUST use only its own app's tests.
24. WHEN the service names a file, it MUST name it from the repository's root.
25. WHEN a report's path fits files of two apps, the service MUST leave it out and add a note that names it.
26. WHEN the repository has apps that were not read, the service MUST name them.
27. WHEN a test in no app folder lies beside or above the app, the service MUST answer `unknown`, not `no_tests_found`.

After a change:

7. WHEN JUnit reports exist for both versions, the service MUST compare every test by class or file plus name, whatever its name.
8. WHEN a test passed on one version and failed on the other, or a replayed response differs, the result MUST be `behavior_changed`.
9. WHEN the result is `no_difference_found`, the service MUST hold all evidence listed under Constraints.
10. WHEN neither clause 8 nor clause 9 applies, the result MUST be `not_verified` with the reasons and the unchecked lines.
11. WHEN a check is read, the service MUST return the next steps in order, each with who does it and whether it is done.
12. WHEN no existing test reaches the change and no report compares the versions, the step that compares them MUST tell the agent to write tests against the old version first.
13. WHEN a changed route has no test that ran on both versions, the service MUST suggest replay as an optional developer step.

Hook:

14. WHEN a session's first code edit comes before any `test_readiness` call, the hook MUST deny that edit once and name the tool.
15. WHEN the file is a test, a document or configuration, the hook MUST print nothing.

## Constraints & Invariants

- `no_difference_found` needs: at least one test that passes on both versions; no flaky, failing-on-both or one-sided test; no weakened test, and the weakened-test check ran; every changed executable code line run by a candidate coverage report; removed lines run by a base coverage report; a candidate mutation report with per-mutant lines that names the changed files and has no survivor on changed lines.
- Changed tests and documents need no coverage. Other files that no report names stay `not_verified`.
- No answer says that a change is safe. Coverage and mutation testing show whether tests would notice a mistake; they do not find regressions.
- `SourceLinkRecord.loads` errs on the side of too many files, `uses` on the side of too few names. A file no test loads has no test; a part a test's code leads to has one; anything between is `unknown`.
- @api/Python-Service/app/bootstrap/links.py names no language or framework. The ranking of where to test first does not follow imports.
- DIA never runs tests (@.archcore/regression/test-results-are-ingested-never-run.adr.md). No agent tool starts a replay.
- Test data comes from the project's fixtures, never from real users. DIA cannot tell the two apart, so this is guidance and a warning.

## Failure Behavior

1. IF the commit is not indexed or the call graph is unavailable, THEN the tool MUST answer `unknown` and tell the agent to look itself.
2. IF both a planned change and a check are given, or neither, THEN the tool MUST refuse the call.
3. IF a report cannot be parsed, THEN the tool MUST refuse the call with the reason.
4. IF the check is not finished, THEN the tool MUST answer `not_verified` with its state.
5. IF the hook cannot read its input or write its marker, THEN it MUST print nothing.

## Conformance

- 1-13, 16-21, F1-F4: `python -m pytest tests/test_test_readiness.py`
- 22-27: `python -m pytest tests/test_changed_apps.py`
- 14-15, F5: `python3 -m unittest ide/mcp/test_dia_hooks.py`; the adapter's schema and limits: `ide/mcp/test_dia_mcp.py`
- Tests tab helpers: web/tests/nextSteps.test.ts

## Clarifications

- 2026-12-31: the user asked for the question before a change and the same check for code that is already changed, for agents and on the Tests tab. The agent is told to ask; the hook that enforces it once is optional. Replay stays a user action.
- 2026-12-31: a trial on a local stack found Python and JavaScript code reported as `no_tests_found` when a test reached it through another file. The user chose to follow imports, not only to answer `unknown`. Clauses 16-21 come from that.
- 2026-12-31: DIA read one app of a repository. The user chose to follow the change: every app with changed files is read. Clauses 22-27 come from that.
- Not followed: names a framework imports without an import statement, such as Nuxt's automatic imports, and code reached only through a browser page.
- A test that asserts a changed behavior shows as failed before and passing now. That is either a fix or a test rewritten to fit the change, so the developer decides.
