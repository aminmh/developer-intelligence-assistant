---
title: "Build the Check-in Improvement Plan"
status: draft
tags:
  - "component:check-ins"
---

## Goal

Ship @.archcore/check-in-calendar/check-in-improvement-plan.spec.md: an AI plan per project from the evidence of a chosen period, prioritized in code, closed by evidence, with a scorecard and per-task outcomes. Branch `feature/checkin-improvement-plan` from `release.1.2.0`; the PR targets `release.1.2.0`.

## Tasks

### Phase 1: Evidence and priority

- [ ] T1 Collect the period's evidence from six sources with stable ids, caps and coverage (clauses 1-7, F1). Check: `app/tests/test_checkin_plan_evidence.py`.
- [ ] T2 Score items and band tasks in code (clause 8). Check: `test_priority_is_computed_and_the_same_for_the_same_input`.

### Phase 2: Writing and storing the plan

- [ ] T3 Build the prompt and normalize the answer: known ids only, one task per id, computed P0 tasks, banded order (clauses 9-14). Check: `app/tests/test_checkin_plan.py`.
- [ ] T4 Store versions with carry-over by lineage, links and the done refusal (clauses 15-17). Check: `test_regenerating_carries_over_working_tasks_with_their_lineage_and_links`, `test_people_never_mark_a_task_done`.

### Phase 3: Progress and outcomes

- [ ] T5 Resolve evidence per source, close and reopen tasks (clauses 18-20). Check: `app/tests/test_checkin_plan_progress.py`.
- [ ] T6 Measure task outcomes over the observation window and the scorecard (clauses 21-24). Check: `test_sentry_outcome_is_a_rate_before_against_after`, `test_a_metric_that_got_worse_reopens_the_task`.
- [ ] T7 Run the weekly round from the scheduler, calling the model only when opted in (clauses 26-27). Check: `test_the_weekly_round_refreshes_and_asks_the_model_only_when_opted_in`.

### Phase 4: Routes and view

- [ ] T8 Add the internal routes with background generation (clause 25, F2-F8). Check: `app/tests/test_checkin_plan_http.py`.
- [ ] T9 Add the web proxy with reader and operator checks (clauses 28-29). Check: plan tests in `web/tests/checkinRoutes.test.ts`.
- [ ] T10 Add the Plan view of the calendar. Check: plan tests in `web/tests/checkinViews.test.ts`.

Proof lines (`proof: <check> @ <sha>`) are added once the work is committed.

## Acceptance Criteria

1. On a project with real Sentry, gate and code-quality data, a developer writes a plan for the last 30 days and every task cites evidence.
2. Resolving a cited check-in and rechecking closes its task and moves the scorecard.
3. A week after a task closes, it shows an outcome with before and after values.

## Dependencies

- @.archcore/check-in-calendar/improvement-plan-priority-is-computed-and-tasks-close-on-evidence.adr.md
- Remote model and per-project remote-source consent (@.archcore/agent-tools/remote-model-source-access-requires-project-consent.adr.md).
