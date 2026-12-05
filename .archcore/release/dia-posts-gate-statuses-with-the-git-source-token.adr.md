---
title: "DIA Posts Release Gate Commit Statuses with the Git Source Token"
status: draft
tags:
  - "api"
  - "auth"
  - "code-quality"
---

## Context

The release gate reaches CI only through a CI step that the developer adds and configures: one secret for the gate call, another step after each deploy to record the baseline, and a CI-provided token (`GITHUB_TOKEN`, `DIA_GITLAB_TOKEN`) for the commit status (@ide/ci/release-gate/release-gate.sh). DIA never calls the GitHub or GitLab APIs itself. The only Git credential it holds is the Git source token, a fetch token kept in the desktop helper's OS keychain under the source's `credential_id` (@api/telemetry-dev/runtime_ssh_credentials.py). The web server reads it through the helper (@web/src/server/codeQualityRoutes.ts `syncGitTarget`). Checks already start when a commit is indexed (@api/Python-Service/app/release/auto.py).

## Decision

- DIA posts the gate outcome as a commit status itself (context `release-gate/<environment>`), with the project's Git source token. The token's owner grants it status-write scope: GitHub `repo:status`, or GitLab `api`.
- The web server posts: it is the only component that can read the token from the helper. It reuses the helper's fetch operation, so the desktop helper needs no update.
- When the token is missing, lacks write scope or the helper is not running, the status stays queued with the reason and is retried. Nothing else fails.
- Statuses link to the gate panel; acceptance stays an operator action in a browser session (@.archcore/release/projects-have-ci-tokens-that-never-accept.adr.md).
- The CI step keeps working for teams that prefer it; both post the same context, so the newest status wins.

Decided by the user on 2026-12-05 ("Reuse the Git source token"). An organization-level token was declined.

## Alternatives Considered

- **Keep CI posting statuses.** Rejected: developers keep a CI file and two steps.
- **A separate status-write token per project.** Rejected: one more secret to set up, for a scope the fetch token can carry.
- **A GitHub App.** Deferred: it needs a hosted endpoint and app installation per organization, which the local-first setup does not have.

## Consequences

- The Git source token becomes a write credential for commit statuses. Its scope is documented in the setup guide.
- Statuses are posted only while the desktop helper runs. A stopped helper delays them; it never posts a wrong one.
- @.archcore/release/release-readiness-gate.spec.md clause 26 is now also met without the CI step.
