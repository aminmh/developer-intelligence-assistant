---
title: "Test Priorities Rank Git Churn, Complexity and Sentry Errors, Cut for Routes a Test Reaches"
status: accepted
tags:
  - "api"
  - "code-quality"
---

## Context

"Where do I test first" needs a rank the developer can trust and argue with. The user chose Git history for change frequency and Sentry for ranking only. The Git source sync already stores up to 500 commits of history next to each synced revision (@api/Python-Service/app/telemetry/git_source.py), and Sentry issues keep in-app frame paths but no request data.

## Decision

1. Three risk factors, each scaled to 0..1 against the project's own maximum: commits that touched the handler's file (weight 0.4), cyclomatic complexity of the handler function from Tree-sitter, one measure for PHP, Python, JavaScript and TypeScript (0.3), and Sentry events pointing at the file, log-scaled (0.3).
2. A missing factor (no Git history, no Sentry connection) is left out and the weights renormalized; it is never counted as zero, and the response names it.
3. Priority is risk for untested routes and a third of it for routes a test reaches by path or import.
4. Every row carries its reasons in words. Author names and emails are never read from history.
5. Risky files no route or page reaches are listed separately, as candidates for symbol tests.

## Alternatives

- **Compare stored revisions for churn.** Works without Git but counts uploads, not changes. Rejected by the user in favor of Git history.
- **Coverage-weighted ranking.** Needs a coverage report first; used later in verification instead.
- **Sentry request data as probes.** Rejected: imports keep no payloads (@.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md).

## Consequences

- Projects uploaded as archives rank without churn until they sync from Git.
- The weights are a starting point; they should be revisited once developers report ranks they disagree with.
- Since 2026-12-20 a linked front end adds a fourth factor, the components and pages that call a route (weight 0.3): clause 41 of @.archcore/agent-test-checks/agent-written-test-checks.spec.md.
