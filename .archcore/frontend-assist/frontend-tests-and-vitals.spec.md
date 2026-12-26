---
title: "Front-End Tests, Coverage and Page Vitals per Component and Screen"
status: accepted
tags:
  - "frontend"
  - "runtime-telemetry"
---

## Purpose & Scope

Normative for three reads about a front end's tests and performance: which test files exercise each component, the line coverage of each component from a coverage report CI uploads, and First Contentful Paint (FCP) and Time to First Byte (TTFB) per screen from browser page spans. Dependents: the UI map view, coding agents through `get_component`, and developers reading screen performance.

Not covered: running tests or collecting coverage (CI does), and the browser snippet that records FCP and TTFB, which lives in the `indexr-otel-library` repository.

## Surface

- UI map `components[].tests`: test files that import the component's file, from @api/Python-Service/app/projects/ui_source/ui_map.py.
- Tool report kind `coverage` in @api/Python-Service/app/projects/ui_source/frontend_reports.py and the upload route in @web/src/server/ideRoutes.ts: lcov text, Istanbul `coverage-summary.json`, or Cobertura XML; rows `{file, lines_total, lines_covered}`.
- `components[].coverage`: `{measured, lines_total, lines_covered, percent}`, added when the map is served by @api/Python-Service/app/projects/frontend/service.py; shown by `get_component` in @ide/mcp/dia_mcp.py.
- Screen views from @api/Python-Service/app/telemetry/browser.py: per view `fcp_ms`, `ttfb_ms` (span attributes `browser.vital.fcp_ms`, `browser.vital.ttfb_ms`); per screen `fcp_p75_ms`, `ttfb_p75_ms`.
- UI map view @web/src/components/UiMapView.vue with tones from @web/src/utils/uiMap.ts: FCP good up to 1800 ms, poor above 3000 ms; TTFB good up to 800 ms, poor above 1800 ms.

## Normative Behavior

1. WHEN the UI map is built, the extractor MUST list for each component the test files that import its file, through barrels.
2. The extractor MUST treat files named `*.spec.*` or `*.test.*`, or under `__tests__`, as test files.
3. WHEN a coverage report arrives, the service MUST store each source file's lines total and lines covered.
4. WHEN the UI map is served, the service MUST add each component's line coverage from the commit's newest coverage upload.
5. WHEN the service matches coverage to a component, it MUST match the component's file by path suffix.
6. WHEN `get_component` answers, the MCP server MUST include the component's tests and coverage.
7. WHEN screen views are read, the service MUST return each view's FCP and TTFB, and each screen's p75 of both.
8. WHEN the UI map view lists screens and views, it MUST show FCP and TTFB with the tones in Surface.

## Constraints & Invariants

- A test file MUST NOT become a component, route or request of the map.
- A component's tests MUST be listed at most 20, sorted by path.
- Coverage MUST read `measured: false` when the commit has no coverage upload, never 0%.
- A component whose file the coverage report omits MUST read `measured: false` with a reason.

## Failure Behavior

1. IF a coverage report does not parse, THEN the service MUST refuse it with 400 naming the kind.
2. IF a page span lacks FCP or TTFB, THEN the service MUST return null for it and leave it out of the p75.

## Conformance

An implementation conforms when it satisfies every MUST clause, invariant and failure rule above.

Given `OrderRow.spec.ts` importing `OrderRow.vue` and an lcov report covering 30 of its 40 lines,
When the UI map is served for that commit,
Then `OrderRow` lists that test and coverage `{measured: true, lines_total: 40, lines_covered: 30, percent: 75.0}`.

Check map (pytest in the `python_api` container; MCP with `python3 -m unittest`; web with `npx tsx --test`):
- 1-2: `tests/test_frontend_ui_map.py` `component_tests`
- 3, F1: `tests/test_frontend_reports.py` `coverage_reports`
- 4-6: `tests/test_frontend_reports.py` `component_coverage`
- 7, F2: `tests/test_browser_screens.py` `fcp_and_ttfb`
- 8: `web/tests/uiMapVitals.test.ts`