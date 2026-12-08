---
title: "Check-in Rules, Templates and CODEOWNERS Assignment"
status: draft
tags:
  - "api"
  - "runtime-telemetry"
---

## Purpose & Scope

Per-project rules decide which Sentry issues, route latency changes and source events (@.archcore/check-in-calendar/check-in-source-events.spec.md) become check-ins, with what severity, due date, verification window and owner (PRD FR-2, FR-5). Rules are YAML, versioned and dry-runnable. Owners can come from CODEOWNERS through a per-project owner map (@.archcore/check-in-calendar/check-in-rules-compare-revisions-and-map-codeowners.adr.md). This replaces the fixed creation, owner and severity behavior of @.archcore/check-in-calendar/check-in-lifecycle.spec.md clauses 9, 13 and 14.

## Surface

- Rules: `parse_rule`, `DEFAULT_RULES`, `match_issue` in @api/Python-Service/app/checkins/rules.py; versions in table `check_in_rules`, rule order in `check_in_rule_sets`.
- CODEOWNERS: `parse_codeowners`, `owners_for` in @api/Python-Service/app/checkins/codeowners.py; map in table `check_in_owner_map`.
- Internal API (@api/Python-Service/app/checkins/http.py): `GET|PUT /checkins/projects/{p}/rules`, `GET /checkins/projects/{p}/rules/{rule_id}/versions`, `POST /checkins/projects/{p}/rules/dry-run`, `GET|PUT /checkins/projects/{p}/owner-map`; `GET /checkins/projects/{p}/rules/stats` belongs to @.archcore/check-in-calendar/check-in-digest-and-noise-budget.spec.md.

Rule YAML:

```yaml
id: new-sentry-issue            # [a-z0-9-]{1,64}, unique per project
name: New Sentry issue
enabled: true
when:
  event: new_issue              # new_issue | issue_regression | route_p95_regression | ci_failed | stale_pull_request | dependabot_alert | custom_event
                                # source-event filters branches, min_age_days, names: see the source-events spec
  environments: [production]    # optional
  min_events: 1                 # optional, issues only
  min_increase_pct: 15          # route_p95_regression only
then:
  severity: from_count          # from_count | critical | high | medium | low
  due_days: 2                   # optional 0..30; default from severity
  assign: [codeowners, project_owner, sync_owner]
verify:
  quiet_hours: 72               # 1..720
```

Default templates: `new-sentry-issue` (enabled), `sentry-issue-regression` (enabled, severity high), `route-p95-regression` (disabled, min_increase_pct 15).

## Normative Behavior

1. WHEN a project has no saved rules, the rule store MUST serve the default templates.
2. WHEN a rule is saved, the rule store MUST keep it as a new version and keep every earlier version.
3. WHEN rule YAML is saved or dry-run, the rule parser MUST reject unknown keys, unknown events and values outside their ranges.
4. WHEN a Sentry sync succeeds, the derivation MUST create a check-in for an issue only when an enabled rule matches it.
5. WHEN several enabled rules match an issue, the derivation MUST apply the first in the project's rule order.
6. WHEN an issue has no check-in, the derivation MUST let `new_issue` and `issue_regression` rules match it, within clause 24.
7. WHEN Sentry marks an issue regressed and its check-in is resolved, the derivation MUST reopen it under an enabled `issue_regression` rule.
8. WHEN creating a check-in, the derivation MUST record the matching rule's id and version on it.
9. WHEN creating a check-in, the derivation MUST set severity and due date from the rule, falling back to the severity table.
10. WHEN creating a check-in, the derivation MUST try the rule's assign sources in order and take the first that yields a member.
11. WHEN the `codeowners` source is tried, the assignment MUST match the innermost in-app frame's path, last matching CODEOWNERS line winning.
12. WHEN a CODEOWNERS owner has an owner-map entry, the assignment MUST yield its member; unmapped owners yield nobody.
13. WHEN verifying a check-in, the verifier MUST use its rule's quiet hours instead of the default window.
14. WHEN an issue rule is dry-run, the check-in API MUST list the issues seen in 7 days it would act on, creating nothing.
15. WHEN a `route_p95_regression` rule is enabled, the latency check MUST compare each route's p95 on the newest revision with traffic against the one before it.
16. WHEN the increase reaches `min_increase_pct` with enough requests on both revisions, the latency check MUST open a `trend` check-in fingerprinted `route:<route id>`.
17. WHEN an awaiting trend check-in's route is within 5% of its baseline past the quiet window, the latency check MUST resolve it.
18. WHEN a trend check-in awaits verification and a revision newer than its done mark still shows the increase, the latency check MUST reopen it.
19. WHEN a dry run names a `route_p95_regression` rule, the check-in API MUST list the routes the latency check would open, creating nothing.
20. WHEN the web server forwards a rule, dry-run or owner-map write, it MUST require operator access to the project.
21. WHEN a resolved trend check-in's route again reaches `min_increase_pct`, the latency check MUST reopen it with reason `regressed`.
22. WHEN a source-event rule is dry-run, the check-in API MUST list no matches and create nothing.
23. WHEN a Sentry sync finds no backlog cutoff, the derivation MUST set it to the project's first Sentry check-in time, else the sync time.
24. WHEN an issue without a check-in was first seen before the cutoff, the derivation MUST create a check-in only under an `issue_regression` rule.
25. WHEN an issue rule is dry-run, the check-in API MUST count backlog issues apart from its matches.
26. WHEN an operator confirms the current backlog count, the check-in API MUST remove the project's open, untouched backlog check-ins and nothing else.

## Constraints & Invariants

- Rule YAML is at most 8 KB; a project holds at most 50 rules.
- A route counts for the latency check only with at least 20 requests on each revision; the baseline is the earlier revision's p95.
- The latency check runs after each successful Sentry sync of a project with an enabled route rule; projects without Sentry get it in a later phase.
- Existing check-ins keep their rule version when a rule changes.
- CODEOWNERS is read from the first of `.github/CODEOWNERS`, `CODEOWNERS`, `docs/CODEOWNERS` found in the issue revision's snapshot; handles and emails compare case-insensitively.

## Failure Behavior

1. IF rule YAML is invalid, THEN the check-in API MUST answer 400 naming the first problem and save nothing.
2. IF the revision's CODEOWNERS cannot be read, THEN the assignment MUST skip the `codeowners` source.
3. IF a dry run names an invalid rule, THEN the check-in API MUST answer 400.
4. IF route latency cannot be read, THEN the latency check MUST change no check-in.
5. IF the latency check fails, THEN the sync hook MUST still finish the sync with its own status.
6. IF route latency cannot be read during a route dry run, THEN the check-in API MUST answer 503.
7. IF the confirmed backlog count differs from the current one, THEN the check-in API MUST answer 409 and remove nothing.

## Conformance

- 1–3, F1: @api/Python-Service/app/tests/test_checkin_rules.py.
- 4–10, 13: @api/Python-Service/app/tests/test_checkin_sentry.py and @api/Python-Service/app/tests/test_checkin_verification.py.
- 11–12, F2: @api/Python-Service/app/tests/test_checkin_codeowners.py.
- 14, 19, 22, F3, F6: @api/Python-Service/app/tests/test_checkin_http.py (22 and F6 in `test_dry_runs_of_source_event_rules_and_unreadable_latency`).
- 15–18, 21, F4–F5: @api/Python-Service/app/tests/test_checkin_latency.py (21 in `test_resolved_trend_checkin_reopens_when_the_route_slows_again`).
- 20: @web/tests/checkinRoutes.test.ts; the editors: @web/tests/checkinViews.test.ts.
