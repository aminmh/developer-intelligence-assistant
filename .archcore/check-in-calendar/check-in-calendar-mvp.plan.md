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

### Phase 4: Rules engine and CODEOWNERS (backend)

Contract: @.archcore/check-in-calendar/check-in-rules.spec.md; decisions in @.archcore/check-in-calendar/check-in-rules-compare-revisions-and-map-codeowners.adr.md.

17. [x] T17 Keep Sentry's issue substatus in stored summaries so regressions are visible

   - files: @api/Python-Service/app/telemetry/sentry/errors.py @api/Python-Service/app/telemetry/sentry/store.py @api/Python-Service/app/tests/test_sentry_import.py
   - covers: none
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_sentry_import.py` passes "test_summary_keeps_the_issue_substatus"
   - proof: `python -m pytest app/tests/test_sentry_import.py` @ 6c4bd57

18. [x] T18 Parse and validate rule YAML with default templates

   - files: @api/Python-Service/app/checkins/rules.py @api/Python-Service/app/tests/test_checkin_rules.py
   - covers: check-in-rules#3, check-in-rules#F1
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_rules.py` passes "test_parser_rejects_unknown_keys_events_and_ranges"
   - proof: `python -m pytest app/tests/test_checkin_rules.py` @ 78988b5

19. [x] T19 Store rule versions per project, serving default templates until one is saved

   - files: @api/Python-Service/app/checkins/rules.py @api/Python-Service/app/tests/test_checkin_rules.py
   - covers: check-in-rules#1-2
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_rules.py` passes "test_saving_a_rule_keeps_earlier_versions"
   - proof: `python -m pytest app/tests/test_checkin_rules.py` @ 4888718

20. [x] T20 Create and verify Sentry check-ins through the project's enabled rules

   - files: @api/Python-Service/app/checkins/sentry.py @api/Python-Service/app/checkins/store.py @api/Python-Service/app/checkins/policy.py @api/Python-Service/app/checkins/rules.py @api/Python-Service/app/checkins/verification.py @api/Python-Service/app/tests/test_checkin_sentry.py @api/Python-Service/app/tests/test_checkin_verification.py
   - covers: check-in-rules#4-10, check-in-rules#13
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_sentry.py` passes "test_issue_matching_no_enabled_rule_creates_no_checkin"
   - proof: `python -m pytest app/tests/test_checkin_sentry.py` @ 8a9c707

21. [x] T21 Assign check-ins from CODEOWNERS through the per-project owner map

   - files: @api/Python-Service/app/checkins/codeowners.py @api/Python-Service/app/checkins/store.py @api/Python-Service/app/telemetry/sentry/sync.py @api/Python-Service/app/tests/test_checkin_codeowners.py
   - covers: check-in-rules#11-12, check-in-rules#F2
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_codeowners.py` passes "test_mapped_owner_of_the_innermost_frame_is_assigned"
   - proof: `python -m pytest app/tests/test_checkin_codeowners.py` @ d30ad7c

22. [x] T22 Serve rules, versions, dry runs and the owner map through the check-in API

   - files: @api/Python-Service/app/checkins/http.py @api/Python-Service/app/tests/test_checkin_http.py
   - covers: check-in-rules#14, check-in-rules#F3
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_http.py` passes "test_dry_run_lists_matches_and_creates_nothing"
   - proof: `python -m pytest app/tests/test_checkin_http.py` @ a14d388

### Phase 5: Performance-regression rule and rules UI

23. [x] T23 Compare each route's p95 between the newest two revisions with traffic

   - files: @api/Python-Service/app/checkins/latency.py @api/Python-Service/app/tests/test_checkin_latency.py
   - covers: check-in-rules#15
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_latency.py` passes "test_routes_slower_by_the_threshold_with_enough_requests"
   - proof: `python -m pytest app/tests/test_checkin_latency.py` @ 6d26a05

24. [x] T24 Open, reopen and resolve trend check-ins from route comparisons under enabled rules

   - files: @api/Python-Service/app/checkins/latency.py @api/Python-Service/app/tests/test_checkin_latency.py
   - covers: check-in-rules#16-18
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_latency.py` passes "test_trend_checkin_opens_then_resolves_when_the_route_recovers"
   - proof: `python -m pytest app/tests/test_checkin_latency.py` @ 18924ed

25. [x] T25 Run the latency check after successful Sentry syncs and in route dry runs

   - files: @api/Python-Service/app/telemetry/sentry/sync.py @api/Python-Service/app/checkins/http.py @api/Python-Service/app/checkins/latency.py @api/Python-Service/app/tests/test_checkin_latency.py @api/Python-Service/app/tests/test_checkin_http.py
   - covers: check-in-rules#19, check-in-rules#F4-F5
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_latency.py` passes "test_sync_runs_the_latency_check_and_survives_clickhouse_errors"
   - proof: `python -m pytest app/tests/test_checkin_latency.py` @ 224eb8c

26. [x] T26 Forward rules, versions, dry runs and the owner map through the web server

   - files: @web/src/server/checkinRoutes.ts @web/tests/checkinRoutes.test.ts
   - covers: check-in-rules#20
   - done when: `cd web && npx tsx --test tests/checkinRoutes.test.ts` passes "only operators change rules and the owner map"
   - proof: `npx tsx --test tests/checkinRoutes.test.ts` @ 6463204

27. [x] T27 Edit, order, dry-run and save a project's rules in a Rules panel

   - files: @web/src/components/checkins/CheckInRules.vue @web/src/components/checkins/CheckInCalendar.vue @web/tests/checkinViews.test.ts
   - covers: none
   - done when: `cd web && npx tsx --test tests/checkinViews.test.ts` passes "rules panel dry-runs and saves the edited list"
   - proof: `npx tsx --test tests/checkinViews.test.ts` @ 95873f0

28. [x] T28 Map CODEOWNERS handles to project members in the Rules panel

   - files: @web/src/components/checkins/CheckInRules.vue @web/tests/checkinViews.test.ts
   - covers: none
   - done when: `cd web && npx tsx --test tests/checkinViews.test.ts` passes "owner map editor saves handles for members"
   - proof: `npx tsx --test tests/checkinViews.test.ts` @ b112bcc

### Phase 6: Source events and GitHub

Contract: @.archcore/check-in-calendar/check-in-source-events.spec.md; decisions in @.archcore/check-in-calendar/check-in-sources-github-polling-webhooks-and-scoped-tokens.adr.md.

29. [x] T29 Accept rule events for CI failures, stale pull requests, Dependabot alerts and custom events

   - files: @api/Python-Service/app/checkins/rules.py @api/Python-Service/app/tests/test_checkin_rules.py
   - covers: check-in-source-events#6-8
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_rules.py` passes "test_source_event_rules_match_their_filters"
   - proof: `python -m pytest app/tests/test_checkin_rules.py` @ 3307b69

30. [x] T30 Derive check-ins from source events, resolving them when the source recovers

   - files: @api/Python-Service/app/checkins/events.py @api/Python-Service/app/tests/test_checkin_events.py
   - covers: check-in-source-events#1-5, check-in-source-events#9
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_events.py` passes "test_recovered_event_resolves_and_missing_keys_recover_complete_types"
   - proof: `python -m pytest app/tests/test_checkin_events.py` @ 5b879dd

31. [x] T31 Serve an internal route that accepts batches of source events

   - files: @api/Python-Service/app/checkins/http.py @api/Python-Service/app/tests/test_checkin_events.py
   - covers: check-in-source-events#F3
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_events.py` passes "test_events_route_rejects_malformed_batches"
   - proof: `python -m pytest app/tests/test_checkin_events.py` @ 7b4b609

32. [x] T32 Map GitHub workflow runs, pull requests and Dependabot alerts to source events

   - files: @web/src/server/githubCheckins.ts @web/tests/githubCheckins.test.ts
   - covers: check-in-source-events#10
   - done when: `cd web && npx tsx --test tests/githubCheckins.test.ts` passes "maps the latest run per workflow on the tracked branch"
   - proof: `npx tsx --test tests/githubCheckins.test.ts` @ 784d33b

33. [x] T33 Poll GitHub sources every 10 minutes with the project's Git token

   - files: @web/src/server/githubCheckins.ts @web/server.ts @web/tests/githubCheckins.test.ts
   - covers: check-in-source-events#11, check-in-source-events#F1-F2
   - done when: `cd web && npx tsx --test tests/githubCheckins.test.ts` passes "polls each GitHub source and skips signals the token cannot read"
   - proof: `npx tsx --test tests/githubCheckins.test.ts` @ 1d4cb15

34. [x] T34 Forward workflow_run, pull_request and dependabot_alert webhooks as source events

   - files: @web/src/server/codeQualityRoutes.ts @web/src/server/githubCheckins.ts @web/tests/githubCheckins.test.ts
   - covers: check-in-source-events#12
   - done when: `cd web && npx tsx --test tests/githubCheckins.test.ts` passes "forwards verified GitHub webhook events"
   - proof: `npx tsx --test tests/githubCheckins.test.ts` @ b432862

### Phase 7: Event tokens and the calendar feed

Contract: @.archcore/check-in-calendar/check-in-event-tokens-and-calendar-feed.spec.md.

35. [x] T35 Issue, list and revoke per-project event tokens for project operators

   - files: @web/src/server/oidcAuth.ts @web/src/server/checkinRoutes.ts @web/server.ts @web/tests/checkinTokens.test.ts
   - covers: check-in-event-tokens-and-calendar-feed#1-3, check-in-event-tokens-and-calendar-feed#10-11
   - done when: `cd web && npx tsx --test tests/checkinTokens.test.ts` passes "event tokens are shown once, hashed, capped and revocable"
   - proof: `npx tsx --test tests/checkinTokens.test.ts` @ 85576ec

36. [x] T36 Accept custom event batches posted with a project event token

   - files: @web/src/server/checkinIngress.ts @web/server.ts @web/tests/checkinIngress.test.ts
   - covers: check-in-event-tokens-and-calendar-feed#4-5, check-in-event-tokens-and-calendar-feed#F1-F2
   - done when: `cd web && npx tsx --test tests/checkinIngress.test.ts` passes "event tokens post custom events only for their project"
   - proof: `npx tsx --test tests/checkinIngress.test.ts` @ 8ebfc1c

37. [x] T37 Issue, show and revoke a personal calendar feed token

   - files: @web/src/server/oidcAuth.ts @web/src/server/checkinRoutes.ts @web/server.ts @web/tests/checkinTokens.test.ts
   - covers: check-in-event-tokens-and-calendar-feed#6
   - done when: `cd web && npx tsx --test tests/checkinTokens.test.ts` passes "a new feed token replaces the old one"
   - proof: `npx tsx --test tests/checkinTokens.test.ts` @ 1500a1a

38. [x] T38 Serve the user's active check-ins as an iCal feed at the secret URL

   - files: @web/src/server/checkinIngress.ts @web/src/server/ics.ts @web/server.ts @web/tests/checkinIngress.test.ts
   - covers: check-in-event-tokens-and-calendar-feed#7-9, check-in-event-tokens-and-calendar-feed#F3-F4
   - done when: `cd web && npx tsx --test tests/checkinIngress.test.ts` passes "the feed lists the user's active dated check-ins as all-day events"
   - proof: `npx tsx --test tests/checkinIngress.test.ts` @ 91a9c5d

39. [x] T39 Create, show once and revoke event tokens in the Rules panel

   - files: @web/src/components/checkins/CheckInRules.vue @web/tests/checkinViews.test.ts
   - covers: none
   - done when: `cd web && npx tsx --test tests/checkinViews.test.ts` passes "rules panel issues an event token once and revokes it"
   - proof: `npx tsx --test tests/checkinViews.test.ts` @ ce71f5e

40. [x] T40 Subscribe to the calendar feed from the Check-ins card

   - files: @web/src/components/checkins/CheckInCalendar.vue @web/tests/checkinViews.test.ts
   - covers: none
   - done when: `cd web && npx tsx --test tests/checkinViews.test.ts` passes "calendar card creates and revokes the feed address"
   - proof: `npx tsx --test tests/checkinViews.test.ts` @ 6138e06

### Phase 8: Daily digest and noise budget

Contract: @.archcore/check-in-calendar/check-in-digest-and-noise-budget.spec.md.

41. [x] T41 Hold check-ins past an owner's weekly budget, letting critical ones through

   - files: @api/Python-Service/app/checkins/store.py @api/Python-Service/app/tests/test_checkin_budget.py
   - covers: check-in-digest-and-noise-budget#1-5
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_budget.py` passes "test_check_ins_past_the_weekly_budget_are_held"
   - proof: `python -m pytest app/tests/test_checkin_budget.py` @ 38bcb45

42. [x] T42 Compute per-rule stats and flag rules that are mostly dismissed

   - files: @api/Python-Service/app/checkins/stats.py @api/Python-Service/app/checkins/http.py @api/Python-Service/app/tests/test_checkin_stats.py
   - covers: check-in-digest-and-noise-budget#6-7
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_stats.py` passes "test_rules_mostly_dismissed_are_flagged"
   - proof: `python -m pytest app/tests/test_checkin_stats.py` @ 3133c89

43. [x] T43 Build each owner's daily digest from due, new and held check-ins

   - files: @api/Python-Service/app/checkins/digest.py @api/Python-Service/app/tests/test_checkin_digest.py
   - covers: check-in-digest-and-noise-budget#8
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_digest.py` passes "test_digest_lists_due_new_and_held_check_ins"
   - proof: `python -m pytest app/tests/test_checkin_digest.py` @ cd93ead

44. [x] T44 Subscribe to the digest and send it daily over SMTP when configured

   - files: @api/Python-Service/app/checkins/digest.py @api/Python-Service/app/checkins/http.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_checkin_digest.py
   - covers: check-in-digest-and-noise-budget#9-11, check-in-digest-and-noise-budget#F1-F3
   - done when: `cd api/Python-Service && python -m pytest app/tests/test_checkin_digest.py` passes "test_due_digests_are_sent_once_a_day"
   - proof: `python -m pytest app/tests/test_checkin_digest.py` @ e718c49

45. [x] T45 Forward digest, budget and rule-stat routes through the web server

   - files: @web/src/server/checkinRoutes.ts @web/tests/checkinRoutes.test.ts
   - covers: none
   - done when: `cd web && npx tsx --test tests/checkinRoutes.test.ts` passes "forwards the digest subscription for the signed-in user"
   - proof: `npx tsx --test tests/checkinRoutes.test.ts` @ 94eb522

46. [x] T46 Show digest settings, held check-ins and rule stats in the check-in views

   - files: @web/src/components/checkins/CheckInCalendar.vue @web/src/components/checkins/CheckInRules.vue @web/tests/checkinViews.test.ts
   - covers: none
   - done when: `cd web && npx tsx --test tests/checkinViews.test.ts` passes "digest settings save the address, hour and weekly budget"
   - proof: `npx tsx --test tests/checkinViews.test.ts` @ 76c54f2

## Waiting on

- A real Sentry project with recurring issues to run the loop end to end on a design-partner project (owner: user).
- An SMTP server (CHECKIN_SMTP_* settings) to deliver the Phase 8 digest; without it the digest is preview-only (owner: user).
- A GitHub token with Actions, Pull requests and Dependabot alerts read access on a real repository, to run Phase 6 end to end (owner: user).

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
- 2026-12-05 closeout review: all 46 task proofs verified, but the user keeps the plan open until the first acceptance criterion runs against a real Sentry project; `test_sync_resolves_after_the_quiet_window` uses fake Sentry data and does not check the activity log.

## Declared Delta

- create adr check-in-calendar-is-built-inside-developer-assistant
- amend prd developer-check-in-calendar (stack and MVP scope follow the ADR)
- create plan check-in-calendar-mvp
- create spec check-in-lifecycle (written 2026-12-05 after Phase 1, recording its behavior)
- create spec check-in-root-cause (before Phase 3)
- create adr check-in-rules-compare-revisions-and-map-codeowners
- create spec check-in-rules (before Phase 4)
- create spec check-in-source-events (before Phase 6)
- create adr check-in-sources-github-polling-webhooks-and-scoped-tokens
- create spec check-in-event-tokens-and-calendar-feed (before Phase 7)
- create spec check-in-digest-and-noise-budget (before Phase 8)
- amend spec check-in-lifecycle (clauses 9, 13, 14 defer to rules)
- amend adr sentry-import-keeps-summaries-not-payloads (summary keeps the issue substatus)
- none spec sentry-runtime-evidence (read only; the sync gains a post-sync hook)
