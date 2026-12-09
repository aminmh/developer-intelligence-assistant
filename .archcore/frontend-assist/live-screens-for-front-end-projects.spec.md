---
title: "Live Screens for Front-End Projects and the Guided Setup"
status: draft
tags:
  - "frontend"
  - "runtime-telemetry"
---

## Purpose & Scope

Normative for the UI map's Live tab when the front end is indexed as a project of its own, and for its guided setup. Dependents: developers opening the Live tab, and the browser telemetry relay in the `developer-assistant-otel` packages.

Not covered: how the snippet records views and how the relay forwards them (see the browser telemetry RFC in this folder).

## Surface

- @api/Python-Service/app/telemetry/browser.py: `screen_views`, `screen_view`, `screen_setup`; each view carries `backend_project_id`.
- Routes in @web/src/server/frontendRoutes.ts: `GET /api/projects/:p/screens`, `/screens/:traceId`, `/screens-setup`.
- A browser view is stamped `ProjectId` = the relaying back end; `browser.frontend.project_id` names a separate front end (`INDEXER_OTEL_BROWSER_PROJECT_ID`).
- Setup steps and checks: @web/src/utils/liveSetup.ts, shown by @web/src/components/LiveSetup.vue.

## Normative Behavior

1. WHEN screen views are read for a project, the service MUST return views it relayed and views naming it as their front end.
2. WHEN a view is returned, the service MUST include the back-end project that relayed it.
3. WHEN a view's requests are read, the service MUST read them from the back-end project that relayed it.
4. IF a user cannot open a view's back-end project, THEN the route MUST replace its requests with their count.
5. WHEN the setup status is read, the service MUST return the project's views, named views, views with FCP, and last arrival.
6. WHEN the setup status is read, the service MUST list back ends sending views that name no front end.
7. WHEN the route returns those back ends, it MUST list only the ones the user can open.
8. WHEN a project has no views, the Live tab MUST show the setup steps for its project and framework.
9. WHEN the Live tab shows a setup check that needs attention, it MUST name the step or setting that fixes it.

## Constraints & Invariants

- Project IDs read from spans MUST match the project identity pattern before they reach SQL.
- Setup code MUST be built from the validated project ID only.

## Failure Behavior

1. IF the setup status cannot be read, THEN the Live tab MUST still show the views and the setup steps.

## Conformance

An implementation conforms when it satisfies every MUST clause, invariant and failure rule above.

Given `skiplanner` relaying views tagged `browser.frontend.project_id = skiplanner-web`,
When a user who can open only `skiplanner-web` opens a view in its Live tab,
Then the view is listed with `backend_project_id: skiplanner`, and its requests show only as a count.

Check map (pytest in the `python_api` container; web with `npx tsx --test`):
- 1-3, invariant 1: `tests/test_browser_screens.py` `relays_them`
- 5-6: `tests/test_browser_screens.py` `setup_status`
- 4, 7: `web/tests/liveScreens.test.ts`
- 8-9, invariant 2: `web/tests/liveSetup.test.ts`