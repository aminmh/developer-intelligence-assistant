---
title: "Generated Tests Are Checked from Reports the Developer Uploads; the App Runs Nothing"
status: accepted
tags:
  - "api"
  - "regression"
---

## Context

The legacy test bootstrapper (@.archcore/test-bootstrapper/implement-legacy-test-bootstrapper.plan.md) must show whether generated characterization tests are worth keeping. A test should pass on the base version, stay stable across repeated runs, and fail when behavior changes. The usual ways to check this run code: the test suite itself, repeated runs, and mutation testing (Infection for PHP, Stryker for JavaScript, mutmut for Python). The app must never build, start or run project code or tests (@.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md).

## Decision

1. The app never runs generated tests or mutation tools. The bundle's README gives the developer the exact commands.
2. The developer, or their CI, uploads the standard reports those commands write: JUnit XML for test results, Cobertura, Clover or lcov for coverage, and the mutation tool's own JSON report.
3. The app reads reports as data and links each result to the bundle's tests by file and test name. It reports per test: passed on base, stable across runs, and mutants killed.
4. A test with no uploaded result stays `unverified`, never `verified`.
5. A test that fails on the base version is marked wrong, not a regression, because characterization tests describe the base version.

## Alternatives

- **Run tests in a sandbox or the analyzer worker.** Rejected for the same reasons as in the run-targets ADR: per-language build knowledge, an 8 GB machine, and the no-execution rules.
- **Trust generated tests without checks.** Rejected: model-written and template tests can assert nothing useful or describe a bug as expected behavior.
- **Pull CI artifacts through the GitHub API.** Kept as a later option. It needs a token scope the app does not hold today.

## Consequences

- Verification works for any runner that writes JUnit XML, which covers PHPUnit, Pest, pytest, Jest and Vitest.
- Verification is only as fresh as the last upload. The report shows the upload time and revision.
- Uploaded reports are untrusted input: size limits, XML parsing without external entities, and no paths outside the bundle.
- Implemented 2026-12-19 in @api/Python-Service/app/bootstrap/reports.py and verify.py: JUnit, Cobertura, Clover, lcov, and mutation JSON (Stryker's schema, Infection's JSON log, mutmut's export-cicd-stats). A generated test is matched by the bundle name in its class, file or (for node:test) suite.
- Proposed on 2026-12-19 to reconcile the bootstrapper's verification step with the no-execution rule. Status stays `draft` until the user accepts it.
