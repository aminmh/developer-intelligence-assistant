---
title: "The Check-in Calendar Is Built Inside Developer Assistant, Not as a Separate Stack"
status: accepted
tags:
  - "api"
  - "frontend"
  - "runtime-telemetry"
---

## Context

The Developer Check-in Calendar PRD (@.archcore/check-in-calendar/developer-check-in-calendar.prd.md) proposed a separate TypeScript stack: Next.js, Node workers, Postgres, pg-boss, cel-js and Arctic.

Developer Assistant already holds most of what the MVP loop needs:

- Per-project Sentry connections, scheduled and manual syncs, and an issue store keyed by `(project_id, issue_id)` (@api/Python-Service/app/telemetry/sentry/sync.py, @api/Python-Service/app/telemetry/sentry/store.py).
- Sentry tokens kept in the OS credential store behind the desktop helper (@web/src/server/sentryRoutes.ts).
- Projects, project roles and auth in the web server; a hosted LLM agent, the symbol graph and change-impact analysis for root-cause evidence.
- Test runners: pytest in @api/Python-Service/pytest.ini and `tsx --test` in @web/package.json.

Its canon also constrains the PRD: the Sentry import keeps summaries, not payloads (@.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md), and the organization platform with team workspaces is deferred (@.archcore/platform/organization-platform-later.plan.md).

## Decision

- Build the Check-in Calendar MVP inside Developer Assistant: check-in logic in the FastAPI service under `api/Python-Service/app/checkins/`, views and proxy routes in the existing web app under `web/`.
- Store check-ins in SQLite, like the Sentry issue store; derive Sentry check-ins at the end of each Sentry sync and source-event check-ins as event batches arrive, without a separate queue.
- Keep the summaries-only rule: a check-in's evidence links Sentry issue summaries and permalinks, never raw event payloads.
- Scope the MVP to projects and their members; team workspaces wait for the organization platform.
- Owner chosen by the user on 2026-12-05 in the planning session.

## Alternatives

- **Standalone codebase on the PRD stack** (Next.js, Postgres, pg-boss): rejected; it re-builds Sentry import, credentials, auth and LLM evidence the product already has, and the plan could name no existing files or test runners.
- **Inside Developer Assistant with the full PRD scope** (team workspaces and raw payloads in the MVP): rejected; it contradicts the summaries-only ADR and the deferred organization-platform plan.

## Consequences

- The PRD's proposed stack table (pg-boss, cel-js, Arctic, Trigger.dev, Svix) no longer applies to the MVP; equivalents come from the existing services or are chosen per phase.
- Sentry and route-latency check-ins follow the Sentry sync schedule, so the PRD's 2-minute latency target holds only as often as syncs run [assumption]; GitHub and custom events apply on arrival.
- Verification for exception check-ins reads "no new events since the done mark" from synced issues, because the sync imports unresolved issues only.
- FR-1's "keep the raw payload for evidence" becomes "keep the issue summary and permalink".
- A later standalone or self-hosted edition (PRD Phase 4) needs its own decision.
