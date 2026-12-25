---
title: "Check-in Rules Compare Route Latency per Revision and Resolve CODEOWNERS Through a Project Owner Map"
status: draft
tags:
  - "api"
  - "auth"
  - "runtime-telemetry"
---

## Context

Phase 4 of @.archcore/check-in-calendar/check-in-calendar-mvp.plan.md adds user-editable rules, a "performance regression against baseline" template and CODEOWNERS assignment (PRD FR-2, FR-5). Two facts constrain them:

- Runtime spans and hourly rollups expire after 168 hours by default (`TELEMETRY_RETENTION_HOURS`, `TELEMETRY_AGGREGATION_RETENTION_HOURS`; @api/Python-Service/app/telemetry/span_schema.py, @api/Python-Service/app/telemetry/runtime.py, @api/Python-Service/app/telemetry/clickhouse.py). A "last 7 days vs the 7 days before" comparison finds no previous week. Rollups are keyed by project and revision (@api/Python-Service/app/telemetry/rollups.py).
- CODEOWNERS names owners as Git handles or emails. Developer Assistant users are OIDC subjects with only `sub`, `email` and `name` (@web/src/server/oidcAuth.ts); memberships keep only the subject, and nothing maps a handle or email to a subject.

## Decision

1. The performance-regression rule compares each route's p95 latency on the current revision with the revision before it, from the existing per-revision rollups.
2. CODEOWNERS owners resolve to project members through a per-project owner map that operators edit: one row per handle or email, naming a member subject.
3. An owner with no mapping resolves to nobody; assignment then falls through the rule's order (project default owner, sync owner) instead of guessing a user.
4. Decided by the user on 2026-12-05 in the planning session.

## Alternatives

- **Week over week** (last 7 days vs the previous 7): rejected; needs retention raised to at least 336 hours, and until then the rule finds nothing.
- **Defer the performance rule**: rejected; the PRD names it an MVP template.
- **Match CODEOWNERS emails to login emails**: rejected; handles such as `@alice` never match, and emails are only known for members with a live session or IDE token.
- **Defer CODEOWNERS**: rejected; the PRD's MVP assigns by CODEOWNERS.

## Consequences

- A latency regression is reported against a revision, so it points at the change that slowed the route; traffic shifts within one revision are not detected.
- Sentry-imported traces are sampled (at most 200 per sync), so the rule needs a minimum request count per route on both revisions.
- Operators maintain the owner map; a CODEOWNERS change that names a new handle assigns nobody until it is mapped.
- CODEOWNERS is read from the issue revision's snapshot archive; the file lookup order belongs to @.archcore/check-in-calendar/check-in-rules.spec.md.
