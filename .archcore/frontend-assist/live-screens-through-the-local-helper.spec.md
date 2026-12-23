---
title: "Live Screens Through the Local Helper and the Browser Extension"
status: draft
tags:
  - "frontend"
  - "runtime-telemetry"
surface: behavior
---

## Purpose & Scope

How screen views reach the Live tab during local development without any change to the project under test: a Chrome extension reports page views to the desktop helper, the helper names the screen from the UI map and forwards it to the local collector, and the Live tab reads views and the back-end requests of each one. Decision record: @.archcore/frontend-assist/live-screens-without-project-setup.rfc.md. Deployed environments keep the same-origin relay of @.archcore/frontend-assist/browser-telemetry-through-a-same-origin-relay.rfc.md. Code: @extension/live-screens/collector.js, @api/telemetry-dev/live_views_local.py, @api/Python-Service/app/projects/frontend/route_match.py, @api/Python-Service/app/telemetry/browser.py, @web/src/components/LiveSetup.vue.

## Surface

- Extension to helper: `POST http://127.0.0.1:47831/live-views`, JSON `{v, origin, spans[]}`; each span has `trace_id`, `span_id`, `start_ms`, `duration_ms`, a `path` (or a page-given `route`) and optional `fcp_ms`, `lcp_ms`, `inp_ms`, `cls`, `ttfb_ms`.
- Live tab to helper, authorized by the helper token: `POST /live-views/site` (register host or host:port, project, revision, route templates), `/live-views/sites` (list), `/live-views/site/remove`.
- Extension to helper: `POST /live-views/lookup`, JSON `{origin}`, answers `{project_id, revision_id}` of the registered site or `{project_id: null}`; used by @.archcore/frontend-assist/component-inspector.spec.md.
- Helper health: `GET /health` reports `api_version` 48 or higher and a `live_views` block with received, forwarded and failed counts.
- Live tab to Python service: screen views and one view's detail, each with `requests_match` of `trace`, `time` or null.

## Normative Behavior

1. WHEN a post to `/live-views` carries an origin other than `chrome-extension://` followed by 32 letters a to p, or `moz-extension://` followed by a lowercase UUID (Firefox), the helper MUST answer 403 and store nothing.
2. WHEN a post is accepted, the helper MUST answer 204 whether or not any span was stored.
3. WHEN the helper stores a span, the helper MUST store the route template that matches the span's path and MUST NOT store the path.
4. WHEN no template matches, the helper MUST store the route `(unmatched)`.
5. WHEN the page host has no registered site, the helper MUST discard the batch.
6. WHEN the helper forwards a batch, the helper MUST set `indexer.code_dirty` to false, the project and revision of the registered site, and the schema version the collector filter requires.
7. WHEN the collector port is not reachable from the host, the helper MUST post the batch from inside the collector's container.
8. WHEN a view starts, the collector script MUST set its CLS to 0 and MUST raise it only on layout shifts without recent input.
9. WHEN a page makes a same-origin `fetch` or XHR request without its own `traceparent`, the collector script MUST add the current view's `traceparent`.
10. WHEN a request goes to another origin, the collector script MUST NOT add a header, because the browser would preflight it.
11. WHEN a view has no request linked by trace ID, the reader MUST list the back-end requests that arrived from 0.5 s before the view started until it ended, and MUST report `requests_match` as `time`.
12. WHEN a view has requests linked by trace ID, the reader MUST use only those and MUST report `requests_match` as `trace`.
13. WHEN a metric was not measured, the Live tab MUST show a dash and MUST NOT show 0.
14. WHEN the Live tab lists screens, it MUST order them by their latest view, newest first, and MUST offer an All screens entry listing every view newest first.
15. WHEN a metric column heading or value is hovered, the Live tab MUST show what the metric measures and its good and poor thresholds.

16. WHEN a page's address names a port, the helper MUST use the site registered for that host and port, and only when there is none the site registered for the host without a port.
17. WHEN a site is registered with a port, the helper MUST remove the same project's registration of that host without a port.
18. WHEN a lookup comes from another computer or from an origin that is not an extension's (clause 1), the helper MUST answer 403.

## Constraints & Invariants

- The helper accepts at most 65,536 bytes and 30 spans per post, starts no older than 1 hour and no later than 5 minutes ahead, and caps durations at 30 minutes.
- Time matching is approximate: requests of another tab or user at the same moment can be included, and the Live tab marks them.
- The helper binds all interfaces today; the origin check does not stop other devices on the network from posting.

## Failure Behavior

1. IF the collector cannot be reached by port or container, THEN the helper MUST count the batch as failed and expose the last error in `/health`.
2. IF reading requests by time fails, THEN the reader MUST still return the views without request counts.
3. IF a timestamp is not a plain ClickHouse stamp, THEN the reader MUST NOT put it in a query.

## Conformance

Covered by @api/telemetry-dev/test_live_views_local.py (clauses 1 to 7, 16, 17, failure 1), @extension/live-screens/collector.test.js (8 to 10), @api/Python-Service/app/tests/test_browser_screens.py (11, 12, 14, failures 2 and 3), @api/Python-Service/app/tests/test_route_match.py (3, 4) and @web/tests/uiMapVitals.test.ts (15). Clause 13 and the Live tab layout were checked by hand on skiplanner. Clause 18 was checked by hand against a running helper for the origin; the other-computer case is not tested.
