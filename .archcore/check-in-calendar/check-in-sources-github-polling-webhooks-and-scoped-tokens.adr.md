---
title: "Check-in Sources: GitHub by Polling and Webhooks; Event and Calendar Feed Tokens Are Their Own Scoped Kinds"
status: draft
tags:
  - "api"
  - "auth"
  - "security"
---

## Context

The PRD's MVP adds GitHub (failed CI, stale pull requests, Dependabot alerts), a generic inbound webhook and an iCal feed as check-in sources and outputs (@.archcore/check-in-calendar/developer-check-in-calendar.prd.md, connector roadmap). The project's Git token lives only in the desktop helper's OS keychain and is read by the web server per call (`gitToken`, @web/src/server/codeQualityRoutes.ts), so GitHub API reads run in the web server while the helper is up. GitHub webhooks exist with one server-wide secret (`CODE_QUALITY_GITHUB_WEBHOOK_SECRET`) and handle only `push` and `deployment_status`. Personal, teammate and CI tokens are accepted only in an `Authorization` header (@.archcore/frontend-assist/ide-tokens-are-personal-read-only-bearer-tokens.adr.md, @.archcore/release/projects-have-ci-tokens-that-never-accept.adr.md), while calendar apps fetch a bare URL.

## Decision

1. GitHub reaches check-ins both ways: the web server polls workflow runs, open pull requests and Dependabot alerts every 10 minutes with the project's Git token, and the existing GitHub webhook also handles `workflow_run`, `pull_request` and `dependabot_alert`.
2. Polling is the reconcile loop: it alone finds stale pull requests by age and recovers anything a missed webhook left open.
3. Generic inbound events authenticate with a new per-project event token: shown once, stored hashed, revocable by project operators, sent as `Authorization: Bearer`, allowed only to post events for its project.
4. The iCal feed authenticates with a new per-user feed token carried in the feed URL: shown once, stored hashed, revocable, valid only for reading that user's feed.
5. Neither new token kind can call any other API; CI and IDE tokens keep their current scope.
6. Chosen by the user on 2026-12-05 in the planning session.

## Alternatives

- **Poll only**: rejected by the user in favour of both; webhooks make CI failures appear within seconds where the instance is reachable.
- **Webhooks only**: rejected; stale pull requests need age-based polling, and an unreachable instance would see nothing.
- **Reuse CI tokens for events**: rejected; it widens the accepted CI-token decision.
- **Accept IDE tokens in the feed URL**: rejected; a leaked feed URL would expose a token that reads the whole IDE API.
- **Defer the feed**: rejected.

## Consequences

- The Git token needs read access to Actions, Pull requests and Dependabot alerts in addition to contents and statuses; a missing permission skips that signal and is reported, not fatal.
- Polling needs the desktop helper running; webhooks need the instance reachable from GitHub.
- A feed URL is a bearer secret; revoking the feed token is the only way to stop a leaked URL.
- GitLab pipelines, merge requests and GitHub Enterprise are not covered yet.
