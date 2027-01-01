---
title: "Runtime Performance Alerts: System Notifications for Slow Requests"
status: draft
tags:
  - "api"
  - "clickhouse"
  - "frontend"
  - "runtime-telemetry"
surface: behavior
---

## Purpose & Scope

Defines when a recorded request raises an operating system notification, how the check stays small on ClickHouse, and which channel shows the alert. Requests that the app does not sample raise no alert.

## Surface

- Detection: @api/Python-Service/app/telemetry/alerts.py; storage and claims: @api/Python-Service/app/telemetry/alert_store.py
- Event `runtime.alert`: @api/Python-Service/app/telemetry/events.py
- API: `/telemetry/runtime/alert-settings` and `/telemetry/runtime/alerts` in @api/Python-Service/app/telemetry/runtime_http.py
- Web server and desktop fallback: @web/src/server/runtimeAlerts.ts
- Browser: @web/src/composables/useRuntimeAlerts.ts and @web/src/ui/runtimeEvents.ts
- Settings: @web/src/components/config/RuntimeAlertsCard.vue
- Desktop: `POST /notify` in @api/telemetry-dev/runtime_setup.py

| Limit | Default | Range |
|---|---|---|
| `request_ms`: request duration over | 1000 | 50 to 600000 |
| `query_ms`: one query over | 200 | 5 to 600000 |
| `repeated_queries`: same group in one request, at least | 10 | 3 to 10000 |
| `memory_mb`: PHP memory above request start, over | 128 | 8 to 65536 |
| `quiet_minutes`: silence per problem | 30 | 1 to 1440 |

## Normative Behavior

### Detection

1. The API MUST keep alerts switched off until an operator or administrator switches them on.
2. WHILE alerts are off, or the span table is not ready, the alert worker MUST NOT query ClickHouse.
3. WHILE alerts are on, the alert worker MUST look for new requests 15 seconds after the previous look ended.
4. The alert worker MUST run on its own thread, so that indexing does not delay alerts.
5. WHEN no request is new, the alert worker MUST NOT read database spans.
6. The alert worker MUST limit each query to 64 MB of memory, one thread and 3 seconds.
7. The alert worker MUST check at most 500 requests per look, slowest first, and each request once.
8. The alert worker MUST wait 10 seconds after a request ends before it checks it, because database spans can arrive later.
9. The alert worker MUST skip benchmark traffic, requests from before alerts were switched on, and revisions that are not indexed.
10. WHEN the alert worker counts repeated queries, it MUST use the group key of @.archcore/runtime-telemetry/runtime-trace-summary.spec.md clause 35.
11. The alert worker MUST NOT alert on framework query groups, as clause 39 of that spec defines them.

### Alerts

12. WHEN one request has several problems, the API MUST create one alert, with the worst problem in the title.
13. WHEN a problem raised an alert, the API MUST keep the same project, route and problem silent for `quiet_minutes`, also across a restart.
14. WHEN one look finds more than three alerts, the API MUST replace the rest with one summary per project.
15. An alert MUST NOT hold SQL, query shapes, URL values, headers or bodies.
16. The API MUST remove alerts after 7 days.

### Delivery

17. WHEN an alert is created, the API MUST publish `runtime.alert` without project data and without waiting for the `runtime.updated` interval.
18. The web server MUST return and accept claims for alerts only of projects the user can open.
19. A browser or the desktop MUST claim an alert before it shows it.
20. The API MUST grant each user one claim per alert, and the desktop a claim only if nobody claimed the alert.
21. WHEN the desktop claimed an alert, the API MUST refuse every later claim.
22. WHEN no browser claimed an alert within 10 seconds, the web server MUST ask the desktop helper to show it.
23. The web server MUST NOT send alerts older than 2 minutes to the helper.
24. WHILE the install runs in server mode, the web server MUST NOT call the helper.
25. WHEN a user clicks a browser alert, the web app MUST open its request in Runtime, also if the request list does not hold it.
26. The web app MUST ask for notification permission only after a click.
27. A `runtime.alert` event MUST NOT refresh the Runtime view.

### Desktop helper

28. The helper MUST accept `/notify` only with a token for operation `runtime-notify`, and each token once.
29. The helper MUST pass notification text as arguments, never as part of a script.

## Constraints & Invariants

- One person sees one alert at most once across tabs and channels.
- The browser channel needs localhost or HTTPS, and a permission per browser.
- A macOS helper notification cannot open the request, and macOS lists it under Script Editor.
- There is no Windows helper notification.
- Memory is what PHP allocated above the start of the request, not container memory.

## Failure Behavior

1. IF a look fails, THEN the alert worker MUST wait 60 seconds, doubling up to 600 seconds, until one succeeds.
2. WHILE the alert worker waits after a failure, the settings page MUST show the reason and the time of the next try.
3. IF the desktop cannot show a notification, THEN the helper MUST answer 503 with a reason.
4. IF the helper does not show a claimed alert, THEN the web server MUST NOT send it again.
5. IF a linked request is no longer stored, THEN the Runtime view MUST say so.

## Conformance

- @api/Python-Service/app/tests/test_runtime_alerts.py covers detection, limits, silence, claims, back-off and the event.
- @web/tests/runtimeAlerts.test.ts covers project access, permissions and the desktop fallback.
- @web/tests/browserRuntimeAlerts.test.ts covers the shared connection, claims and the click address.
- @api/telemetry-dev/test_runtime_setup_flows.py covers the helper token and the notification text.
