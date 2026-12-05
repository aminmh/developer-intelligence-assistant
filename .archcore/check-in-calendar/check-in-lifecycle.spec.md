---
title: "Check-in Lifecycle and Sentry Verification"
status: draft
tags:
  - "api"
  - "runtime-telemetry"
---

## Purpose & Scope

The contract for check-ins in Developer Assistant: their lifecycle, how Sentry syncs create, reopen and verify them, and the internal API the web server calls. It covers the MVP loop of @.archcore/check-in-calendar/developer-check-in-calendar.prd.md as decided in @.archcore/check-in-calendar/check-in-calendar-is-built-inside-developer-assistant.adr.md. Views, rules, other sources and the digest are out of scope.

## Surface

- Store: `CheckInStore` in @api/Python-Service/app/checkins/store.py — tables `check_ins`, `check_in_activity`, `check_in_projects` in `checkins.sqlite` beside `sentry.sqlite`. `check_ins` also carries `rule_id`, `rule_version`, `quiet_hours` and `held`; the other tables in that file belong to the rules, root-cause and digest specs.
- Derivation: `derive_from_sentry` in @api/Python-Service/app/checkins/sentry.py; owner, severity and due date in @api/Python-Service/app/checkins/policy.py.
- Verifier: `verify_sentry` in @api/Python-Service/app/checkins/verification.py.
- Sync hook: `run_sync` in @api/Python-Service/app/telemetry/sentry/sync.py calls the derivation, then the verifier, then the route-latency check (`derive_latency` in @api/Python-Service/app/checkins/latency.py).
- Internal API (@api/Python-Service/app/checkins/http.py): `GET /checkins`, `GET /checkins/{id}`, `POST /checkins/{id}/transition`, `GET|PUT /checkins/projects/{project_id}/owner`. Other routes under `/checkins` belong to @.archcore/check-in-calendar/check-in-root-cause.spec.md, @.archcore/check-in-calendar/check-in-rules.spec.md, @.archcore/check-in-calendar/check-in-source-events.spec.md and @.archcore/check-in-calendar/check-in-digest-and-noise-budget.spec.md; the web server's event-token and feed routes belong to @.archcore/check-in-calendar/check-in-event-tokens-and-calendar-feed.spec.md.

Activity actors: the `X-User-Id` user for API moves and analyses (`system` when an analysis names none), and `sentry`, `github`, `custom` or `runtime` for source-driven moves.

Statuses: `open`, `in_progress`, `awaiting_verification`, `resolved`, `snoozed`, `dismissed`.

| From | Allowed targets |
| --- | --- |
| open | in_progress, awaiting_verification, snoozed, dismissed |
| in_progress | open, awaiting_verification, snoozed, dismissed |
| awaiting_verification | open, in_progress, resolved |
| resolved | open |
| snoozed | open, in_progress, dismissed |
| dismissed | open |

Dismiss reasons: `noise`, `duplicate`, `wont_fix`, `not_mine`, `other`.

| Severity | Event count | Due (end of UTC day) |
| --- | --- | --- |
| critical | ≥ 1000 | same day |
| high | ≥ 100 | +2 days |
| medium | ≥ 10 | +5 days |
| low | < 10 | +7 days |

## Normative Behavior

1. WHEN a check-in is created, the store MUST give it status `open` and log one `created` activity.
2. The store MUST hold at most one check-in per project and fingerprint.
3. WHEN a status move is requested, the store MUST allow only the moves in the transition table.
4. WHEN a check-in moves to `awaiting_verification`, the store MUST record the done time.
5. WHEN a check-in reopens from `awaiting_verification`, `resolved` or `dismissed`, the store MUST increment its reopen count and clear the done time.
6. WHEN a check-in moves to `dismissed`, the store MUST require one of the listed dismiss reasons.
7. WHEN a check-in moves to `snoozed`, the store MUST require a return date in the future.
8. WHEN a status or owner changes, the store MUST append one activity entry naming the actor.
9. WHEN a Sentry sync succeeds, the derivation MUST fingerprint each check-in it creates `sentry:<issue id>`; which issues qualify follows @.archcore/check-in-calendar/check-in-rules.spec.md.
10. WHEN a Sentry sync succeeds, the derivation MUST refresh existing check-ins' evidence from the stored issue summary, never an event payload.
11. WHEN an issue was last seen after its resolved check-in's resolution, the derivation MUST reopen it with reason `new_events`; reopening on `regressed` follows @.archcore/check-in-calendar/check-in-rules.spec.md.
12. WHILE a check-in is dismissed, the derivation MUST leave its status unchanged.
13. WHEN an assignment source yields a subject starting with `system:`, the derivation MUST skip that source.
14. WHEN a rule sets severity `from_count` or no `due_days`, the Sentry derivation MUST use the severity table.
15. WHEN a Sentry sync succeeds, the verifier MUST reopen awaiting check-ins whose issue was seen after the done time, with reason `verification_failed`.
16. WHEN a complete sync listing shows the quiet window passed since the done time, the verifier MUST resolve a `sentry` check-in with reason `quiet_window`.
17. The check-in API MUST NOT accept `resolved` as a requested status.
18. WHEN the check-in API moves a check-in, it MUST record the `X-User-Id` user as the actor.

## Constraints & Invariants

- A resolved check-in always carries a done time: the user's mark for Sentry and trend check-ins, the source's automatic mark for source-event check-ins.
- Moving a check-in to `in_progress` or `awaiting_verification` clears its `held` flag (@.archcore/check-in-calendar/check-in-digest-and-noise-budget.spec.md); releasing a held check-in logs no activity.
- Evidence holds only summary fields: issue id, exception type, count, first and last seen, permalink, symbol id, release, environment, revision id (@.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md).
- The quiet window defaults to 72 hours; a rule's `verify.quiet_hours` overrides it.
- Latency and source-event check-ins take severity, due date and resolution from their own specs (@.archcore/check-in-calendar/check-in-rules.spec.md 15-18, @.archcore/check-in-calendar/check-in-source-events.spec.md).
- Verification reads the 1,000 most recently seen issues of the project.

## Failure Behavior

1. IF a Sentry sync fails, THEN the sync hook MUST change no check-in.
2. IF deriving or verifying check-ins raises, THEN the sync hook MUST finish the sync with its own status and report `checkins_failed`.
3. IF a sync's listing is incomplete or rate-limited, THEN the verifier MUST NOT resolve any check-in.
4. IF a requested move is not in the transition table, THEN the check-in API MUST answer 409.
5. IF a dismiss reason or snooze date is missing or invalid, THEN the check-in API MUST answer 400.
6. IF a transition request names no user, THEN the check-in API MUST answer 400.
7. IF the internal secret is missing or wrong, THEN the check-in API MUST answer 401.

## Conformance

Tests in @api/Python-Service/app/tests/:

- 1–8: `test_checkin_store.py` (`test_create_opens_a_check_in_once_per_fingerprint`, `test_lifecycle_rejects_invalid_transition`, `test_reopen_counts_and_clears_the_done_mark`, `test_dismiss_needs_a_listed_reason_and_snooze_a_future_date`).
- 9–12, F1, F2: `test_checkin_sentry.py`.
- 13–14: `test_checkin_policy.py`.
- 15–16, F3: `test_checkin_verification.py`.
- 17–18, F4–F7: `test_checkin_http.py`.
