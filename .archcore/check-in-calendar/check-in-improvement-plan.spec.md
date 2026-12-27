---
title: "Check-in Improvement Plan: Prioritized Tasks from Project Evidence, Closed and Measured by That Evidence"
status: draft
tags:
  - "component:check-ins"
---

## Purpose & Scope

One AI-written improvement plan per project, inside the Check-in Calendar. It reads the evidence of a period the developer chooses, ranks the work by computed priority, closes tasks only when their evidence is gone, and measures whether the work made the project better. Decisions behind it: @.archcore/check-in-calendar/improvement-plan-priority-is-computed-and-tasks-close-on-evidence.adr.md. Out of scope: a tracker sync (Jira, Linear); only its stable lineage and link table exist.

## Surface

- Python: `checkins/plan_evidence.py` (`parse_period`, `collect_pack`, `Sources`), `plan_priority.py`, `improvement_plan.py` (`build_prompt`, `normalize_plan`, `generate`), `plan_store.py` (`PlanStore`), `plan_progress.py` (`resolve_states`, `refresh`, `view`), `plan_outcomes.py`, `plan_service.py` (`create_plan`, `refresh_due_plans`), `plan_http.py`.
- Internal routes under `/checkins/projects/{project_id}/plan`: `GET`, `POST` (202, body `{period_from, period_to}`), `POST /refresh`, `PUT /tasks/{task_id}` (`{status?, assign?, owner_sub?}`), `GET /history`, `GET`/`PUT /settings`.
- Web proxy: the same paths under `/api/runtime/projects/:projectId/checkins/plan`; view `web/src/components/checkins/CheckInPlan.vue` (the Plan view of the calendar).
- Evidence ids: `checkin:<id>`, `gate:<acceptance_key>`, `cq:<sha16(rule|file)>`, `route:<route_id>`, `sentry:<issue_id>`, `contract:<event_id>`. `gate` means the project's newest finished regression check; the name is kept from the removed release gate so stored plans still open (@.archcore/release/release-gate-is-removed.adr.md).
- SQLite tables in `checkins.sqlite`: `improvement_plans`, `improvement_plan_tasks`, `improvement_plan_evidence`, `improvement_plan_snapshots`, `improvement_plan_activity`, `improvement_plan_settings`, `improvement_plan_links`.

## Normative Behavior

1. WHEN a plan is requested without dates, the service MUST use the 30 days ending today.
2. The collector MUST keep only evidence observed inside the chosen period, per source.
3. The collector MUST skip a check-in that is not active (open, in progress, awaiting verification, snoozed).
4. The collector MUST identify a code-quality finding by rule and file, never by line.
5. The collector MUST identify a regression finding by its `acceptance_key`.
6. The collector MUST leave out a slow route or Sentry issue that an active check-in already tracks.
7. The collector MUST cap each source and the pack at 150 items, highest score first.
8. The service MUST compute every item's score and band in code, as `plan_priority.py` defines.
9. The prompt MUST label the evidence as data, never instructions, and supply each item's band.
10. WHEN the answer cites an id the prompt did not supply, the normalizer MUST drop that id.
11. The normalizer MUST give each evidence id to one task only and drop tasks left without evidence.
12. WHEN the model leaves a P0 item uncited, the normalizer MUST add it as a `computed` task.
13. The service MUST order tasks by band first; the model's order applies only inside a band.
14. The service MUST accept an owner hint only from the project's candidate owners.
15. WHEN a plan is stored, the store MUST make it the project's only current version.
16. WHEN a new task's evidence overlaps an accepted or in-progress task's by Jaccard ≥ 0.5, the store MUST carry that task's status, owner and lineage.
17. The store MUST refuse any person's move to `done`.
18. WHEN every item a task cites is resolved or dismissed, the resolver MUST close the task as done.
19. WHEN an item of a done task is present again, the resolver MUST reopen the task to in progress.
20. The resolver MUST NOT treat an `unknown` item as resolved.
21. WHEN a task closes, the service MUST record its metric and open a 7-to-14-day observation window.
22. WHEN the window ends, the service MUST judge the outcome improved, unchanged, regressed or not measurable.
23. WHEN the outcome is regressed, the service MUST reopen the task.
24. WHEN the plan is read, the scorecard MUST compare the evidence period with the same-length window ending now.
25. WHEN the plan is read, the service MUST recheck progress at most once every 15 minutes.
26. The weekly round MUST refresh each current plan whose newest snapshot is at least 7 days old.
27. The weekly round MUST call the model only where auto-regenerate is on, consent is given and a remote model is configured.
28. The web server MUST let project members read, refresh and move tasks, and only operators generate, assign or change settings.
29. The web server MUST refuse a task id outside `ipt_` + 32 hex, and the status `done`.
30. WHEN a regression finding of the pack cites a contract source, the collector MUST leave out that source's contract item and count it as `covered_by_gate`.
31. IF a source cannot be read during a recheck, THEN the resolver MUST keep its items' last states.
32. IF a scorecard metric is unknown on either side, THEN the scorecard MUST show no delta for it.
33. WHEN an untracked Sentry issue was first seen before the project's backlog cutoff, the collector MUST mark its item `backlog`.

## Constraints & Invariants

- The plan never changes a check-in, a severity or a regression finding.
- Metrics are project- or task-level only, never per person.
- The evidence pack carries summaries only: no source code, titles redacted and capped at 200 characters, prompt under 24,000 characters.
- Generation uses the remote model only (`fallback_to_local=False`) under the project's remote-source consent.

## Failure Behavior

- F1: IF a source raises, THEN the collector MUST record it `unavailable` and continue.
- F2: IF no source has evidence in the period, THEN the run MUST fail with `nothing_to_plan`.
- F3: IF the answer cites no known evidence, THEN the run MUST fail with `plan_unusable` and keep the previous plan.
- F4: IF the model cannot be reached, THEN the run MUST fail with `model_failed`, logging the error type only.
- F5: IF consent is missing, THEN `POST /plan` MUST answer 409; IF no remote model is configured, 503.
- F6: IF a plan is already being written for the project, THEN `POST /plan` MUST answer 409.
- F7: IF the period is malformed, in the future or longer than 180 days, THEN `POST /plan` MUST answer 400.
- F8: IF a task belongs to another project, THEN the task route MUST answer 404.

## Conformance

Each clause is checked by the plan task that covers it, in the build plan related to this spec.
