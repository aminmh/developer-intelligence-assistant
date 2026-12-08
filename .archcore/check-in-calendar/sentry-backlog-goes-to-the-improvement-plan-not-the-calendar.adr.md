---
title: "The Sentry Backlog Goes to the Improvement Plan, Not the Calendar"
status: draft
tags:
  - "component:check-ins"
---

## Context

The first Sentry sync of a project turned every issue Sentry already had into a check-in. On the first real project (skiplanner, 2026-12-06) that was 564 check-ins in one sync: 43 noisy errors became critical and were due the same day, so they were overdue on day one, and 506 went past the owner's weekly budget and were held off the week. The week view showed one check-in on 2026-12-08 and nothing a developer could plan around. A due date per old error is a commitment nobody made.

## Decision

1. Each project gets a backlog cutoff: the time of its first Sentry sync, or of its first Sentry check-in for projects connected before this decision (@.archcore/check-in-calendar/check-in-rules.spec.md 23).
2. An issue Sentry first saw before the cutoff opens no check-in, unless Sentry marks it regressed and an `issue_regression` rule matches (clause 24). Errors that start after the cutoff open check-ins as before.
3. Backlog issues stay in the Sentry store, so the improvement plan reads them as untracked Sentry issues, marked `backlog`, and ranks and groups them (@.archcore/check-in-calendar/check-in-improvement-plan.spec.md).
4. Check-ins already created for backlog issues can be moved off the calendar by an operator, only if nobody touched them (still open, never moved, reopened, assigned by hand or analyzed), and only for the count the operator confirmed (clause 26, F7).

## Alternatives

- **Keep the calendar as is and rely on the weekly budget.** The budget hides the flood instead of planning it; the week stays misleading.
- **A `backlog` status on check-ins.** It keeps one row per old error in every view and metric, and touches the lifecycle, digest and stats.
- **Spread backlog due dates over the coming weeks.** It invents commitments; the plan's computed priority is a better order than an even spread.

## Consequences

- The calendar holds work that arrived after a project was connected; the plan holds the inherited debt.
- A backlog error that keeps firing without Sentry marking it regressed does not come back as a check-in; it rises in the plan by event count instead.
- The plan reads up to 30 untracked Sentry issues per period, highest event count first.
