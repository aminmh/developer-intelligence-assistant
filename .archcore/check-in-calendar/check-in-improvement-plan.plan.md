---
title: "Build the Check-in Improvement Plan"
status: draft
tags:
  - "component:check-ins"
---

## Goal

Ship @.archcore/check-in-calendar/check-in-improvement-plan.spec.md: an AI plan per project from the evidence of a chosen period, prioritized in code, closed by evidence, with a scorecard and per-task outcomes. Branch `feature/checkin-improvement-plan` on `release.1.2.1`; PR #59 targets `release.1.2.1`.

## Tasks

### Phase 1: Evidence and priority

1. [x] T1 Collect the period's evidence from six sources with stable ids, caps and coverage

   - files: @api/Python-Service/app/checkins/plan_evidence.py @api/Python-Service/app/tests/plan_fakes.py @api/Python-Service/app/tests/test_checkin_plan_evidence.py
   - covers: check-in-improvement-plan#1-7, check-in-improvement-plan#30, check-in-improvement-plan#F1
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_plan_evidence.py` passes "test_a_contract_break_the_gate_reports_is_listed_once_as_the_gate_finding"
   - proof: `python -m pytest app/tests/test_checkin_plan_evidence.py` @ c46601a

2. [x] T2 Score items and band tasks in code

   - files: @api/Python-Service/app/checkins/plan_priority.py @api/Python-Service/app/tests/test_checkin_plan_evidence.py
   - covers: check-in-improvement-plan#8
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_plan_evidence.py` passes "test_priority_is_computed_and_the_same_for_the_same_input"
   - proof: `python -m pytest app/tests/test_checkin_plan_evidence.py -k priority` @ 304199b

### Phase 2: Writing and storing the plan

3. [x] T3 Build the prompt and normalize the answer: known ids only, one task per id, computed P0 tasks, banded order

   - files: @api/Python-Service/app/checkins/improvement_plan.py @api/Python-Service/app/tests/test_checkin_plan.py
   - covers: check-in-improvement-plan#9-14
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_plan.py` passes "test_an_uncited_p0_item_becomes_a_task_of_its_own_and_bands_order_the_plan"
   - proof: `python -m pytest app/tests/test_checkin_plan.py` @ 304199b

4. [x] T4 Store versions with carry-over by lineage, links and the done refusal

   - files: @api/Python-Service/app/checkins/plan_store.py @api/Python-Service/app/checkins/plan_service.py @api/Python-Service/app/tests/test_checkin_plan.py
   - covers: check-in-improvement-plan#15-17, check-in-improvement-plan#F2
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_plan.py` passes "test_regenerating_carries_over_working_tasks_with_their_lineage_and_links"
   - proof: `python -m pytest app/tests/test_checkin_plan.py` @ 304199b

### Phase 3: Progress and outcomes

5. [x] T5 Resolve evidence per source, close and reopen tasks

   - files: @api/Python-Service/app/checkins/plan_progress.py @api/Python-Service/app/tests/test_checkin_plan_progress.py
   - covers: check-in-improvement-plan#18-20, check-in-improvement-plan#31
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_plan_progress.py` passes "test_a_task_closes_on_its_evidence_and_reopens_when_it_comes_back"
   - proof: `python -m pytest app/tests/test_checkin_plan_progress.py` @ 304199b

6. [x] T6 Measure task outcomes over the observation window, and the scorecard

   - files: @api/Python-Service/app/checkins/plan_outcomes.py @api/Python-Service/app/tests/test_checkin_plan_progress.py
   - covers: check-in-improvement-plan#21-24, check-in-improvement-plan#32
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_plan_progress.py` passes "test_a_metric_that_got_worse_reopens_the_task"
   - proof: `python -m pytest app/tests/test_checkin_plan_progress.py` @ 304199b

7. [x] T7 Run the weekly round from the scheduler, calling the model only when opted in

   - files: @api/Python-Service/app/checkins/plan_service.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_checkin_plan_progress.py
   - covers: check-in-improvement-plan#26-27
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_plan_progress.py` passes "test_the_weekly_round_refreshes_and_asks_the_model_only_when_opted_in"
   - proof: `python -m pytest app/tests/test_checkin_plan_progress.py -k weekly` @ 304199b

### Phase 4: Routes and view

8. [x] T8 Add the internal routes with background generation

   - files: @api/Python-Service/app/checkins/plan_http.py @api/Python-Service/app/runs/model.py @api/Python-Service/app/tests/test_checkin_plan_http.py
   - covers: check-in-improvement-plan#25, check-in-improvement-plan#F3-F8
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_plan_http.py` passes "test_an_empty_period_or_an_unusable_answer_fails_the_run_and_keeps_the_previous_plan"
   - proof: `python -m pytest app/tests/test_checkin_plan_http.py` @ 304199b

9. [x] T9 Add the web proxy with reader and operator checks

   - files: @web/src/server/checkinRoutes.ts @web/tests/checkinRoutes.test.ts
   - covers: check-in-improvement-plan#28-29
   - done when: `cd web && npx tsx --test --test-name-pattern=plan tests/checkinRoutes.test.ts` passes "plan tasks: id and status are checked, done is never forwarded, assigning needs an operator"
   - proof: `npx tsx --test --test-name-pattern=plan tests/checkinRoutes.test.ts` @ 304199b

10. [x] T10 Add the Plan view of the calendar

   - files: @web/src/components/checkins/CheckInPlan.vue @web/src/components/checkins/CheckInCalendar.vue @web/tests/checkinViews.test.ts
   - covers: check-in-improvement-plan#24, check-in-improvement-plan#28
   - done when: `cd web && npx tsx --test --test-name-pattern=plan tests/checkinViews.test.ts` passes "plan groups tasks by band, shows skipped sources, the scorecard and progress"
   - proof: `npx tsx --test --test-name-pattern=plan tests/checkinViews.test.ts` @ 304199b

## Acceptance Criteria

1. On a project with real Sentry, gate and code-quality data, a developer writes a plan for the last 30 days and every task cites evidence.
2. Resolving a cited check-in and rechecking closes its task and moves the scorecard.
3. A week after a task closes, it shows an outcome with before and after values.

## Dependencies

- @.archcore/check-in-calendar/improvement-plan-priority-is-computed-and-tasks-close-on-evidence.adr.md
- Remote model and per-project remote-source consent (@.archcore/agent-tools/remote-model-source-access-requires-project-consent.adr.md).
