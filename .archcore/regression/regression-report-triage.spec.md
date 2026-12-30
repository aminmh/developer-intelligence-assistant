---
title: "Regression Report Triage: Code Roles, Review Order, Summary and Paged Detail"
status: accepted
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Purpose & Scope

Extends @.archcore/regression/regression-check.spec.md so a large check stays readable. Motivating case: skiplanner-api check `rc_e5fc579041cf496ba79c5e97839bbc0e` had a 4.9 MB report, with 5,475 symbols, 5,031 uncovered items, 382 routes and 52 package changes, rendered as about 11 flat sections. Its 5 suspected regressions were all migration `getDescription` methods.

Covered: code roles, equivalence review order, the check summary and attention list, paged row reads, the web view's triage layout.

Not covered: how evidence is computed (the parent spec), replay and test generation behavior (unchanged; only moved into a tab).

## Surface

- Capability `CODE_ROLES` with `CodeRoleRecord(pattern, role, source)` in @api/Python-Service/app/agent/core/capability.py and records.py; providers in the Symfony and Laravel plugins.
- Symbol row field `role`: `production`, `test`, `migration`, `generated`; report field `roles` (count per role).
- `GET /projects/{id}/regression-checks/{check_id}` returns the check with `summary` and without row arrays.
- `GET /projects/{id}/regression-checks/{check_id}/rows?section=&verdict=&role=&coverage=&q=&sort=&offset=&limit=`, where section is `routes`, `symbols`, `packages`, `rules`, `other_requests` or `dependencies` (module dependency rows, @.archcore/regression/dependency-and-boundary-diff.spec.md).
- Attention kinds, most severe first: replay difference, breaking contract change, introduced ERROR rule finding, broken boundary rule, removed while called, model-judged suspected regression, major or downgraded runtime package.
- Row filters: `verdict` (for packages the change kind, for rules `introduced` or `fixed`, for dependencies `added` or `removed`), `role` (`production` by default, `all` for every role), `coverage` (`none` means no test, span or replay; or `test`, `runtime`, `replay`, `route`), `q` (text in name or path). `sort` is `severity` (default) or `path`.
- `summary`: `counts`, `roles`, `attention[]`, `attention_total`, `review` (reviewed, eligible, reason), `impact` (coverage, reasons in words), `sections` (row count per section; `support` counts the non-production symbols), `uncovered` (routes and symbols), `roles_known`, `size_warning`, `notes`.
- Web: @web/src/components/regression/RegressionCheck.vue split into a header, an attention list and tabs Test changes (@.archcore/agent-test-checks/agent-written-test-checks.spec.md; only while the module `test-checks` runs), Routes, Changed code, Dependencies & API, Static rules, Replay & tests. It shows on the Tests tab of Code Quality (@web/src/components/regression/TestsView.vue).

## Normative Behavior

1. WHEN a check runs, the regression service MUST give each changed symbol the role of the longest matching `CODE_ROLES` pattern.
2. IF no `CODE_ROLES` record matches a symbol's path, THEN the regression service MUST give it role `production`.
3. WHEN a symbol's role is not `production`, the regression service MUST leave it out of verdict counts, `uncovered` and equivalence review.
4. WHEN the shared finding rules or the agent tool read symbols, they MUST skip symbols whose role is not `production`.
5. WHEN the equivalence reviewer spends its budget, it MUST review modified production symbols that routes depend on first.
6. WHEN two modified production symbols tie on route reach, the equivalence reviewer MUST review the one with more impacted callers first.
7. WHEN a client reads one check, the regression service MUST return `summary` and no section's row array.
8. WHEN the summary is built, the regression service MUST list every attention-kind item in `attention`, most severe first.
9. WHEN attention items exceed 20, the regression service MUST return the 20 most severe and `attention_total`.
10. WHEN review left eligible symbols unreviewed, the summary MUST give reviewed and eligible counts with the stop reason.
11. WHEN changed production symbols exceed 500, the summary MUST carry a `size_warning` advising a closer base revision. [assumption: threshold]
12. WHEN rows are requested, the regression service MUST apply every given filter and return at most 100 rows with a total.
13. WHEN a done check is shown, the web view MUST show the verdict header and attention list above every detail tab.
14. WHEN a detail tab lists rows, the web view MUST load them page by page through the rows route.
15. WHEN the Changed code tab lists symbols, the web view MUST group them by file, show production code first and keep each other role behind its own button with its count.
16. WHEN a base revision is preselected, the web view MUST choose the newest ready revision older than the candidate.

## Constraints & Invariants

- The stored `report_json` stays complete; summary and rows are views over it. The agent tool, agent verification and the improvement plan keep reading the store.
- `uncovered` is not shown as its own list; it becomes the coverage filter "No test or runtime data" on Routes and Changed code, so no row appears twice.
- Core modules never name a language or framework (@.archcore/regression/regression-evidence-comes-from-framework-capabilities.adr.md).
- Decision record: @.archcore/regression/regression-verdicts-cover-production-code-only.adr.md.

## Failure Behavior

1. IF the framework has no `CODE_ROLES` provider, THEN the report MUST list `code_roles` in `partial`.
2. IF a rows request names an unknown section or a limit above 100, THEN the regression service MUST refuse it with 422.
3. IF a stored check predates roles, THEN the regression service MUST treat every symbol as `production` and say so in the summary.

## Conformance

Check map (`docker compose run --rm --no-deps python-api python -m pytest tests/<file> -k <name>`):

- 1–3, F1: test_regression_check.py::test_code_roles_classify_and_exclude
- 4: test_regression_findings.py::test_findings_skip_non_production_symbols, test_navigation_tools.py::test_regression_check_skips_non_production
- 5–6: test_regression_equivalence.py::test_review_order_prefers_route_reach
- 7–11, F3: test_regression_check.py::test_summary_attention_and_review_counts
- 12, F2: test_regression_check.py::test_rows_paged_and_filtered
- 12 (proxy): web `npx tsx --test tests/regressionRoutes.test.ts`
- 14–16 (helpers): web `npx tsx --test tests/regressionView.test.ts`
- 13–16: web `npm run lint`, `npx vite build`, and the browser check on skiplanner-api in the plan

Given the skiplanner-api revision pair, When the check is re-run, Then no migration or test symbol is `suspected_regression`, the summary lists only production attention items, and the check read response is under 100 KB.
