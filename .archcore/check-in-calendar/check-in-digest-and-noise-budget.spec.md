---
title: "Check-in Daily Digest, Weekly Noise Budget and Rule Stats"
status: draft
tags:
  - "api"
  - "frontend"
---

## Purpose & Scope

Keep check-ins trusted by limiting how many reach a person each week and summarizing the rest daily (PRD FR-8 daily digest, FR-9 noise control, NFR noise budget). Covers the per-user weekly budget, held check-ins, per-rule stats, the digest's content and its delivery by e-mail. Slack delivery is out of scope.

## Surface

- Budget: `check_in_user_settings` (owner, weekly budget) and the `held` flag on `check_ins` in @api/Python-Service/app/checkins/store.py.
- Stats: `rule_stats` in @api/Python-Service/app/checkins/stats.py; `GET /checkins/projects/{p}/rules/stats`.
- Digest: `build_digest`, `send_due_digests` in @api/Python-Service/app/checkins/digest.py; subscriptions in `check_in_digest_subscriptions`; routes `GET|PUT|DELETE /checkins/digest/subscription`, `GET /checkins/digest/preview` (acting user from `X-User-Id`).
- Web: forwarded under `/api/checkins/digest…` and `/api/runtime/projects/{p}/checkins/rules/stats` (@web/src/server/checkinRoutes.ts); settings in @web/src/components/checkins/CheckInCalendar.vue, stats in @web/src/components/checkins/CheckInRules.vue.

## Normative Behavior

1. WHEN a check-in is created for an owner who already received their weekly budget of check-ins, the store MUST mark it held.
2. WHEN a held check-in would be critical, the store MUST NOT hold it.
3. WHEN counting an owner's week, the store MUST count check-ins created for them since Monday 00:00 UTC that were not held.
4. WHEN an owner sets no budget, the store MUST use 10 per week.
5. WHEN a held check-in moves to `in_progress` or `awaiting_verification`, the store MUST clear its held flag.
6. WHEN rule stats are read, the stats MUST give per rule the check-ins opened, dismissed and resolved, and the median hours to resolve.
7. WHEN a rule opened at least 5 check-ins and half or more were dismissed, the stats MUST flag it for tuning.
8. WHEN a digest is built, the digest MUST list overdue, then due-today, then held, then newly created check-ins, each once, by severity.
9. WHEN a digest has nothing to list, the sender MUST NOT send it.
10. WHEN a subscribed user's hour arrives and no digest went out that UTC day, the sender MUST send one to the subscribed address.
11. WHEN a digest is sent, the sender MUST record the time so the next digest starts from it.

## Constraints & Invariants

- Budgets range from 1 to 100 per week; unassigned check-ins never count and are never held.
- Delivery uses Python's `smtplib` with `CHECKIN_SMTP_HOST`, `CHECKIN_SMTP_PORT`, `CHECKIN_SMTP_USER`, `CHECKIN_SMTP_PASSWORD`, `CHECKIN_SMTP_FROM` and `CHECKIN_SMTP_STARTTLS`; without a host nothing is sent and the preview still works.
- A digest holds check-in titles, severities, projects and links only, as plain text.
- Held check-ins stay in the list view and the feed; the week view leaves them out and shows how many are held.
- Overdue and due-today sections hold only `open` and `in_progress` check-ins. Stats and the digest read at most 1,000 check-ins each.
- The digest lists the owner's check-ins in every project and does not recheck project access when sending: membership lives in the web server, the sender runs in the API [assumption — known gap; a removed member keeps receiving titles of check-ins still assigned to them].

## Failure Behavior

1. IF SMTP is not configured, THEN the sender MUST skip delivery and keep `last_sent_at` unchanged.
2. IF sending one digest fails, THEN the sender MUST keep `last_sent_at` unchanged and continue with the next subscriber.
3. IF a subscription names an invalid e-mail address, an hour outside 0–23 or a budget outside 1–100, THEN the check-in API MUST answer 400 and change nothing.

## Conformance

- 1–5: @api/Python-Service/app/tests/test_checkin_budget.py.
- 6–7: @api/Python-Service/app/tests/test_checkin_stats.py.
- 8–11, F1–F3: @api/Python-Service/app/tests/test_checkin_digest.py.
- Web: @web/tests/checkinRoutes.test.ts and @web/tests/checkinViews.test.ts.
