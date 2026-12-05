---
title: "Check-in Event Tokens and the Personal Calendar Feed"
status: draft
tags:
  - "api"
  - "auth"
  - "frontend"
  - "security"
---

## Purpose & Scope

Two credentials that work without a browser session (@.archcore/check-in-calendar/check-in-sources-github-polling-webhooks-and-scoped-tokens.adr.md decisions 3-5): per-project event tokens let scripts post custom events (PRD FR-1 generic webhook), and a personal feed token opens an iCal feed of the user's check-ins (PRD FR-8). Events then follow @.archcore/check-in-calendar/check-in-source-events.spec.md.

## Surface

- Token store: `checkin_tokens` in the web auth store (@web/src/server/oidcAuth.ts); event tokens `evt_<24 hex>.<43 base64url>`, feed tokens `cal_<24 hex>.<43 base64url>`; only SHA-256 hashes are kept.
- Management (session): `GET|POST /api/runtime/projects/{p}/checkins/event-tokens`, `DELETE …/event-tokens/{id}`; `GET|POST|DELETE /api/checkins/feed-token` (@web/src/server/checkinRoutes.ts).
- Ingress (no session, @web/src/server/checkinIngress.ts): `POST /api/checkin-events/projects/{p}` with `Authorization: Bearer evt_…`; `GET /api/checkin-feed/{cal token}.ics`.
- UI: event tokens in @web/src/components/checkins/CheckInRules.vue; feed subscription in @web/src/components/checkins/CheckInCalendar.vue.

## Normative Behavior

1. WHEN a token is issued, the token store MUST return its text once and keep only its hash.
2. WHEN a project operator issues an event token, the token store MUST bind it to that project and the issuer.
3. WHEN a project already holds 20 event tokens, the token store MUST refuse another.
4. WHEN an event token is presented, the ingress MUST accept it only for its own project while the issuer can still operate that project.
5. WHEN an event batch is accepted, the ingress MUST forward it as source `custom` with only `custom_event` events.
6. WHEN a user issues a feed token, the token store MUST replace any feed token the user already holds.
7. WHEN a feed token is presented, the ingress MUST accept it only for reading that user's feed.
8. WHEN serving a feed, the ingress MUST list the user's active check-ins with a due date in projects the user can still access.
9. WHEN serving a feed, the ingress MUST render each check-in as an all-day event on its due date with a stable UID.
10. WHEN a token is revoked, the token store MUST delete it so it stops working on the next request.
11. WHEN listing event tokens, the check-in routes MUST show names, issuers and use times, never token text or hashes.

## Constraints & Invariants

- Event tokens expire after 365 days; feed tokens do not expire and are revoked by the user.
- An event token cannot call any other API, and a feed token cannot either; IDE and CI tokens are not accepted at these endpoints.
- Ingress bodies are capped at 256 KB and 200 events; a batch with any event other than `custom_event`, or a `complete_types` naming anything else, is answered 400. Body-size and JSON errors may answer 413 or 400 before the token check, and still never reach the API.
- Feed responses send `Content-Type: text/calendar`, `Cache-Control: private, max-age=300` and `Referrer-Policy: no-referrer`; text fields are escaped per RFC 5545 and lines folded at 75 octets.

## Failure Behavior

1. IF an event token is missing, malformed, unknown, expired or for another project, THEN the ingress MUST answer 401 without reaching the API.
2. IF the issuer of an event token can no longer operate its project, THEN the ingress MUST answer 403.
3. IF a feed token is unknown or revoked, THEN the ingress MUST answer 404.
4. IF the check-in API is unavailable, THEN the feed MUST answer 503 rather than an empty calendar.

## Conformance

- 1–3, 6, 10–11: @web/tests/checkinTokens.test.ts.
- 4–5, 7–9, F1–F4: @web/tests/checkinIngress.test.ts.
- UI: @web/tests/checkinViews.test.ts.
