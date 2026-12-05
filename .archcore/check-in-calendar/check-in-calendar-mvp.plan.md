---
title: "Build the Check-in Calendar MVP Inside Developer Assistant"
status: draft
tags:
  - "api"
  - "frontend"
  - "runtime-telemetry"
---

## Goal

Deliver the MVP loop of @.archcore/check-in-calendar/developer-check-in-calendar.prd.md inside Developer Assistant, per @.archcore/check-in-calendar/check-in-calendar-is-built-inside-developer-assistant.adr.md: a synced Sentry issue becomes an owned, dated check-in that resolves only after Sentry stays quiet.

Phase 1 builds the backend loop on the existing Sentry sync (@api/Python-Service/app/telemetry/sentry/sync.py, `run_sync`) and issue store (@api/Python-Service/app/telemetry/sentry/store.py, `SentryIssueStore`). Later phases add the views, AI analysis, rules, more sources, and the digest.

## Tasks

### Phase 1: Check-in loop on Sentry syncs

1. [x] T1 Create a SQLite check-in store with lifecycle transitions and an activity log

   - files: @api/Python-Service/app/checkins/__init__.py @api/Python-Service/app/checkins/store.py @api/Python-Service/app/tests/test_checkin_store.py
   - covers: check-in-lifecycle#1-8
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_store.py` passes "test_lifecycle_rejects_invalid_transition"
   - proof: `python -m pytest app/tests/test_checkin_store.py` @ 1ade35d

2. [x] T2 Create or update one check-in per synced Sentry issue when a sync finishes

   - files: @api/Python-Service/app/checkins/sentry.py @api/Python-Service/app/telemetry/sentry/sync.py @api/Python-Service/app/tests/test_checkin_sentry.py
   - covers: check-in-lifecycle#9-10, check-in-lifecycle#F1-F2
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_sentry.py` passes "test_resync_updates_instead_of_duplicating"
   - proof: `python -m pytest app/tests/test_checkin_sentry.py` @ d58630d

3. [x] T3 Reopen a resolved check-in when its Sentry issue records new events

   - files: @api/Python-Service/app/checkins/sentry.py @api/Python-Service/app/checkins/store.py @api/Python-Service/app/tests/test_checkin_sentry.py
   - covers: check-in-lifecycle#11-12
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_sentry.py` passes "test_new_events_reopen_resolved_checkin"
   - proof: `python -m pytest app/tests/test_checkin_sentry.py` @ b68804b

4. [x] T4 Assign each new check-in an owner and a severity-based due date

   - files: @api/Python-Service/app/checkins/policy.py @api/Python-Service/app/checkins/sentry.py @api/Python-Service/app/checkins/store.py @api/Python-Service/app/telemetry/sentry/sync.py @api/Python-Service/app/telemetry/sentry/http.py @api/Python-Service/app/tests/test_checkin_policy.py
   - covers: check-in-lifecycle#13-14
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_policy.py` passes "test_owner_falls_back_to_sync_owner"
   - proof: `python -m pytest app/tests/test_checkin_policy.py` @ 659a644

5. [x] T5 Resolve awaiting-verification check-ins after a quiet window; reopen them on new events

   - files: @api/Python-Service/app/checkins/verification.py @api/Python-Service/app/telemetry/sentry/sync.py @api/Python-Service/app/tests/test_checkin_verification.py
   - covers: check-in-lifecycle#15-16, check-in-lifecycle#F3
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_verification.py` passes "test_quiet_window_resolves_checkin"
   - proof: `python -m pytest app/tests/test_checkin_verification.py` @ 6905bea

6. [x] T6 Serve check-in listing, snooze, dismiss and done transitions through FastAPI routes

   - files: @api/Python-Service/app/checkins/http.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_checkin_http.py
   - covers: check-in-lifecycle#17-18, check-in-lifecycle#F4-F7
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_http.py` passes "test_dismiss_requires_reason"
   - proof: `python -m pytest app/tests/test_checkin_http.py` @ 970ae26

### Phase 2: Calendar, list and detail views

The views use the API contract of @.archcore/check-in-calendar/check-in-lifecycle.spec.md; they add no clause of their own, so their tasks cover none.

7. [x] T7 Forward check-in routes through the web server, checking project access first

   - files: @web/src/server/checkinRoutes.ts @web/server.ts @web/tests/checkinRoutes.test.ts
   - covers: none
   - done when: `cd web && npx tsx --test tests/checkinRoutes.test.ts` passes "forwards transitions with the signed-in user"
   - proof: `npx tsx --test tests/checkinRoutes.test.ts` @ 55b7876

8. [x] T8 Group check-ins into calendar days by due date, overdue first

   - files: @web/src/components/checkins/calendar.ts @web/tests/checkinCalendar.test.ts
   - covers: none
   - done when: `cd web && npx tsx --test tests/checkinCalendar.test.ts` passes "puts overdue check-ins first"
   - proof: `npx tsx --test tests/checkinCalendar.test.ts` @ d6afa62

9. [x] T9 Show a project's check-ins as a week calendar and a filterable list

   - files: @web/src/components/checkins/CheckInCalendar.vue @web/src/components/RuntimeView.vue @web/tests/checkinViews.test.ts
   - covers: none
   - done when: `cd web && npx tsx --test tests/checkinViews.test.ts` passes "calendar lays the week out by due day" (compiled-setup harness, as in @web/tests/runtimeSchema.test.ts)
   - proof: `npx tsx --test tests/checkinViews.test.ts` @ e866265

10. [x] T10 Show check-in detail with evidence, activity, done, snooze and dismiss actions

   - files: @web/src/components/checkins/CheckInDetail.vue @web/src/components/checkins/CheckInCalendar.vue @web/tests/checkinViews.test.ts
   - covers: none
   - done when: `cd web && npx tsx --test tests/checkinViews.test.ts` passes "detail dismisses with a reason and reports refusals"
   - proof: `npx tsx --test tests/checkinViews.test.ts` @ 21db168

### Phase 3: AI root cause for exception check-ins

Contract: @.archcore/check-in-calendar/check-in-root-cause.spec.md. Recent-commit evidence is deferred: no helper lists commits touching a file.

11. [x] T11 Build the root-cause prompt from the issue summary and redacted frame source

   - files: @api/Python-Service/app/checkins/root_cause.py @api/Python-Service/app/tests/test_checkin_root_cause.py
   - covers: check-in-root-cause#2-4, check-in-root-cause#F4
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_root_cause.py` passes "test_prompt_holds_summary_and_redacted_frame_source"
   - proof: `python -m pytest app/tests/test_checkin_root_cause.py` @ 2071949

12. [x] T12 Turn the model answer into a hypothesis, dropping evidence it was not given

   - files: @api/Python-Service/app/checkins/root_cause.py @api/Python-Service/app/tests/test_checkin_root_cause.py
   - covers: check-in-root-cause#5-6
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_root_cause.py` passes "test_answer_drops_unknown_evidence_refs"
   - proof: `python -m pytest app/tests/test_checkin_root_cause.py` @ 6943f05

13. [x] T13 Store one analysis per check-in with a helpful rating

   - files: @api/Python-Service/app/checkins/store.py @api/Python-Service/app/tests/test_checkin_store.py
   - covers: check-in-root-cause#7, check-in-root-cause#9
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_store.py` passes "test_analysis_replaces_previous_and_clears_rating"
   - proof: `python -m pytest app/tests/test_checkin_store.py` @ f04394f

14. [x] T14 Serve analysis and rating routes behind remote-source consent

   - files: @api/Python-Service/app/checkins/http.py @api/Python-Service/app/checkins/store.py @api/Python-Service/app/tests/test_checkin_http.py
   - covers: check-in-root-cause#1, check-in-root-cause#8, check-in-root-cause#F1-F3, check-in-root-cause#F5
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_http.py` passes "test_analysis_needs_remote_consent"
   - proof: `python -m pytest app/tests/test_checkin_http.py` @ c7b0751

15. [x] T15 Forward analysis and rating requests through the web server

   - files: @web/src/server/checkinRoutes.ts @web/tests/checkinRoutes.test.ts
   - covers: check-in-root-cause#10
   - done when: `cd web && npx tsx --test tests/checkinRoutes.test.ts` passes "forwards analysis requests for the project's own check-ins"
   - proof: `npx tsx --test tests/checkinRoutes.test.ts` @ be9c193

16. [x] T16 Show the hypothesis, confidence, evidence and rating buttons in the detail panel

   - files: @web/src/components/checkins/CheckInDetail.vue @web/tests/checkinViews.test.ts
   - covers: none
   - done when: `cd web && npx tsx --test tests/checkinViews.test.ts` passes "detail asks for an analysis and rates it"
   - proof: `npx tsx --test tests/checkinViews.test.ts` @ b4c970e

### Phase 4: Rules, templates and ownership

Covers: none — no check-in spec yet; rules editable in the UI and as YAML, default templates (new issue, issue regression, performance regression against the trace baseline), CODEOWNERS assignment; expand when Phase 3 is proven.

### Phase 5: GitHub source, inbound webhook and iCal feed

Covers: none — no check-in spec yet; GitHub failed CI, stale PRs and Dependabot through the existing git source, a generic inbound webhook, a per-user iCal feed; expand when Phase 4 is proven.

### Phase 6: Daily digest and noise budget

Covers: none — no check-in spec yet; daily email digest, per-user weekly budget with overflow into the digest, per-rule stats; expand when Phase 5 is proven.

## Waiting on

- A real Sentry project with recurring issues to run the loop end to end on a design-partner project (owner: user).
- A mail transport (SMTP host or provider) for the Phase 6 digest (owner: user).

## Acceptance Criteria

- On one project with a connected Sentry project, a scheduled sync followed by a done mark and a second sync past the quiet window leaves the check-in resolved, with every transition in its activity log.
- A Sentry sync that fails or is skipped changes no check-in.
- Every phase's checks pass at the commit that proves its last task.

## Dependencies

- @.archcore/runtime-telemetry/sentry-runtime-evidence.spec.md — the sync and issue store Phase 1 builds on.
- @.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md — evidence stays summaries and permalinks.
- @.archcore/check-in-calendar/check-in-calendar-is-built-inside-developer-assistant.adr.md — codebase, storage and MVP scope.
- @.archcore/platform/organization-platform-later.plan.md — team workspaces wait for it.

## Clarifications

- 2026-12-05: the user chose to build inside Developer Assistant over a standalone codebase on the PRD stack, and over keeping team workspaces and raw payloads in the MVP.
- The default quiet window is 72 hours, configurable per check-in [assumption — PRD open question].

## Declared Delta

- create adr check-in-calendar-is-built-inside-developer-assistant
- amend prd developer-check-in-calendar (stack and MVP scope follow the ADR)
- create plan check-in-calendar-mvp
- create spec check-in-lifecycle (written 2026-12-05 after Phase 1, recording its behavior)
- create spec check-in-root-cause (before Phase 3)
- none spec sentry-runtime-evidence (read only; the sync gains a post-sync hook)
