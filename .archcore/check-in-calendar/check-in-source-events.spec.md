---
title: "Check-ins from Source Events: GitHub CI, Pull Requests, Dependabot and Custom Events"
status: draft
tags:
  - "api"
  - "frontend"
---

## Purpose & Scope

Sources other than Sentry report normalized events; rules turn them into check-ins, and the source's own recovery resolves them (PRD FR-1, FR-7). This covers GitHub workflow runs, open pull requests and Dependabot alerts, reached by polling and webhooks (@.archcore/check-in-calendar/check-in-sources-github-polling-webhooks-and-scoped-tokens.adr.md), and custom events. Event and feed tokens are out of scope here.

## Surface

- Events: `derive_from_events` in @api/Python-Service/app/checkins/events.py; internal route `POST /checkins/projects/{p}/events` in @api/Python-Service/app/checkins/http.py.
- Rules: events `ci_failed`, `stale_pull_request`, `dependabot_alert`, `custom_event` in @api/Python-Service/app/checkins/rules.py, with filters `branches`, `min_age_days`, `names`.
- GitHub: mappers and the poller in @web/src/server/githubCheckins.ts; webhook events in @web/src/server/codeQualityRoutes.ts.
- Custom events: posted to `POST /api/checkin-events/projects/{p}` (@web/src/server/checkinIngress.ts), which accepts only `custom_event`; its token rules belong to @.archcore/check-in-calendar/check-in-event-tokens-and-calendar-feed.spec.md.

Event shape: `{source: github|custom, type, key, title, url, severity, occurred_at, state: active|recovered, details}`. Check-in fingerprint: `<source>:<type>:<key>`. Keys: `workflow:<id>:<branch>`, `pr:<number>`, `dependabot:<number>`, or the sender's own key for custom events.

## Normative Behavior

1. WHEN an active event has no check-in, the derivation MUST create one only when an enabled rule of its type matches.
2. WHEN an active event matches an existing open check-in, the derivation MUST refresh its evidence.
3. WHEN an active event arrives for a resolved check-in, the derivation MUST reopen it with reason `regressed`.
4. WHEN a recovered event arrives for a check-in that is not dismissed or resolved, the derivation MUST resolve it with reason `source_recovered`.
5. WHEN a batch declares a type complete, the derivation MUST treat that type's unresolved check-ins missing from the batch as recovered.
6. WHEN a `stale_pull_request` rule is checked, the matcher MUST require the pull request's days since update to reach `min_age_days` (7 when unset).
7. WHEN a `ci_failed` rule names branches, the matcher MUST match only runs on those branches.
8. WHEN a `custom_event` rule names event names, the matcher MUST match only those names.
9. WHEN an event carries a severity and the rule says `from_count`, the derivation MUST use the event's severity.
10. WHEN the web server polls a GitHub source, it MUST report the latest run per workflow on the tracked branch.
11. WHEN polling, the web server MUST report open pull requests and Dependabot alerts, each marked complete only within one 100-item page.
12. WHEN the GitHub webhook receives `workflow_run`, `pull_request` closed or `dependabot_alert`, it MUST forward the mapped event.

## Constraints & Invariants

- A batch holds at most 200 events; `details` stays under 2 KB per event and holds no source code or secrets.
- Only GitHub sources on github.com are polled; GitLab and GitHub Enterprise are not covered yet.
- Dismissed check-ins never change status from source events.

## Failure Behavior

1. IF GitHub refuses or fails one signal, THEN the poller MUST skip that signal for the source and log it.
2. IF the Git token cannot be read, THEN the poller MUST skip the source until the next round.
3. IF an event is malformed, THEN the events route MUST answer 400 and change nothing.

## Conformance

- 1–9, F3: @api/Python-Service/app/tests/test_checkin_events.py and @api/Python-Service/app/tests/test_checkin_rules.py.
- 10–12, F1–F2: @web/tests/githubCheckins.test.ts.
