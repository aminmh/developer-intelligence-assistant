---
title: "Add Browser Profiling Evidence to Screen Views"
status: draft
tags:
  - "frontend"
  - "runtime-telemetry"
---

## Goal

Implement @.archcore/browser-profiling/browser-profiling-evidence.spec.md under @.archcore/browser-profiling/browser-profiling-stays-in-the-snippet-and-cross-browser.adr.md: a front-end developer can see where a slow interaction spent its time, time their own code, rank screens by poor experiences, compare two revisions, and see third-party cost, in Chrome and Firefox.

Baseline (2026-12-19):
- Built: snippet, relay, request link and Live tab from Phase 6 of @.archcore/frontend-assist/frontend-developer-assistance.plan.md (tasks 29–31), Laravel only for the relay route.
- Gap found while planning: the collector keep list drops `browser.vital.fcp_ms` and `browser.vital.ttfb_ms`, which the relay already sends.
- The library repositories (`developer-assistant-otel-core`, `-laravel`, `-symfony`) have no test suite. This plan adds dependency-free checks to the core package.
- Browser support checked on 2026-12-19: Event Timing with `interactionId` in Chrome and Firefox 144+; Long Animation Frames and JS Self-Profiling in Chromium only.

## Declared Delta

- create adr browser-profiling-stays-in-the-snippet-and-cross-browser
- create spec browser-profiling-evidence
- amend code snippet and relay in `aminmh/developer-assistant-otel-core` (`resources/browser.js`, `src/BrowserTelemetry.php`, `docs/`)
- amend code collector keep list and checks (@api/telemetry-dev/collector-runtime.yaml)
- amend code screen reads and add revision comparison (@api/Python-Service/app/telemetry/browser.py, @api/Python-Service/app/telemetry/http.py)
- amend code web proxy, types and Live tab (@web/src/server/frontendRoutes.ts, @web/src/utils/uiMap.ts, @web/src/components/UiMapView.vue)
- amend doc @README.md (per @.archcore/keep-github-repository-page-current.rule.md)
- none adr requests-record-their-browser-screen-view-instead-of-joining-its-trace (the request link is unchanged)

## Tasks

### Phase 1: Snippet and relay (`developer-assistant-otel-core`)

1. [x] T1 Interaction phases and type, one span per interaction
   - files: `resources/browser.js`, `tests/browser.test.mjs`
   - covers: browser-profiling-evidence#1-3, #F2
   - done when: `node --test tests/browser.test.mjs` passes
   - proof: `node --test tests/browser.test.mjs` (6 passed; the phase rule was corrected after T12 found pointerdown supplying the phases) in developer-assistant-otel-core @ 2b45945

2. [x] T2 Developer measures under a prefix
   - files: `resources/browser.js`, `tests/browser.test.mjs`
   - covers: browser-profiling-evidence#4-7, #13
   - done when: `node --test tests/browser.test.mjs` passes
   - proof: `node --test tests/browser.test.mjs` in developer-assistant-otel-core @ d581a2d

3. [x] T3 Third-party resources, script split, device class and connection
   - files: `resources/browser.js`, `tests/browser.test.mjs`
   - covers: browser-profiling-evidence#8-12
   - done when: `node --test tests/browser.test.mjs` passes, including the check that no host name leaves the page
   - proof: `node --test tests/browser.test.mjs` in developer-assistant-otel-core @ d581a2d

4. [x] T4 Relay validates and exports the new fields and `browser.measure`
   - files: `src/BrowserTelemetry.php`, `tests/browser-telemetry-test.php`
   - covers: browser-profiling-evidence#14-17, #F3
   - done when: `php tests/browser-telemetry-test.php` prints `14 checks passed`
   - proof: `php tests/browser-telemetry-test.php` (14 checks passed, PHP 8.6) in developer-assistant-otel-core @ d581a2d

5. [x] T5 Document the attributes and measures
   - files: `docs/attribute-schema.md`, `docs/installation.md`
   - covers: browser-profiling-evidence#4-5, #12
   - proof: docs reviewed with the code in developer-assistant-otel-core @ d581a2d

### Phase 2: Collector and reading (this repository)

6. [x] T6 Keep the new attributes, FCP and TTFB; check fixed words; allow `browser.measure`
   - files: @api/telemetry-dev/collector-runtime.yaml, @api/Python-Service/app/tests/test_browser_screens.py
   - covers: browser-profiling-evidence#18-20
   - done when: `python -m pytest tests/test_browser_screens.py -k collector` passes (skips inside the API container, where the collector file is not mounted)
   - proof: `pytest tests/test_browser_screens.py` (16 passed locally; the collector check skips in the API image) @ ff51370

7. [x] T7 Poor views, device split, revisions list; detail with phases, measures and attribution
   - files: @api/Python-Service/app/telemetry/browser.py, @api/Python-Service/app/tests/test_browser_screens.py
   - covers: browser-profiling-evidence#21-27, #F1
   - done when: `docker compose run --rm --no-deps -v $PWD/Python-Service/app:/app python-api python -m pytest tests/test_browser_screens.py` passes
   - proof: `pytest tests/test_browser_screens.py` in the `api-python-api` image (15 passed, 1 skipped) @ ff51370

8. [x] T8 Revision comparison endpoint
   - files: @api/Python-Service/app/telemetry/browser.py, @api/Python-Service/app/telemetry/http.py, @api/Python-Service/app/tests/test_browser_screens.py
   - covers: browser-profiling-evidence#28-33, #F1
   - detail: `GET /telemetry/runtime/projects/{project_id}/screen-comparison?base=&head=`; percentiles with ClickHouse `quantileExact`, verdicts in Python.
   - done when: as T7
   - proof: `pytest tests/test_browser_screens.py` in the `api-python-api` image @ ff51370

### Phase 3: Web

9. [x] T9 Proxy the comparison with project access and revision checks
   - files: @web/src/server/frontendRoutes.ts, @web/tests/uiMap.test.ts
   - covers: browser-profiling-evidence#28
   - done when: `cd web && npx tsx --test tests/uiMap.test.ts` passes
   - proof: `npx tsx --test tests/uiMap.test.ts` (6 passed), `npm run lint` clean @ ff51370

10. [x] T10 Live tab: poor share, where the time went, before/after comparison
    - files: @web/src/utils/uiMap.ts, @web/src/components/UiMapView.vue, @web/tests/uiMap.test.ts
    - covers: browser-profiling-evidence#34-37
    - done when: helper tests pass and the component compiles
    - proof: `npx tsx --test tests/*.test.ts tests/**/*.test.ts` (384 passed) and `npm run build` @ ff51370

11. [x] T11 README
    - files: @README.md
    - covers: @.archcore/keep-github-repository-page-current.rule.md
    - proof: README section reviewed with the code @ ff51370

### Phase 4: Verification in the running app

12. [x] T12 Run end to end against pizza-builder
    - detail: publish the core package change, update the Laravel app's dependency, rebuild the runtime collector image, open screens in Chrome and Firefox, add one `performance.measure('app:…')`, and check the Live tab: phases, measures, third-party counts, "Chromium only" note in Firefox, and a comparison between two front-end revisions.
    - done when: each spec clause 34–37 is seen in the app in both browsers, and the stored spans carry no URL or host name (`SELECT SpanAttributes FROM otel_spans_full WHERE SpanName LIKE 'browser.%'`).
    - proof: Live tab and stored-span query in Chromium and Firefox 162 against pizza-builder, with developer-assistant-otel-core 2b45945 @ 6dc854e
    - progress (2026-12-19, Chromium only): snippet injected by hand into pizza-builder with the change applied to the local `indexr-otel-library` checkout (reverted afterwards); clauses 34, 35 and 37 seen in the Live tab; one pointer span per tap; `app:` measure kept and an unprefixed one dropped; 12 stored spans hold only the listed attributes. It found the phase bug fixed in developer-assistant-otel-core 2b45945. Firefox 162 pass the same day, snippet injected by hand into a real Firefox: a Firefox view shows INP 352 ms in the Live tab and, in "Where the time went", Desktop, server response and first paint, the tap as 352 ms (input delay 2, processing 350, paint 0), `app:e2e.render` 150 ms, 57 third-party resources, and "Script time per origin is reported by Chromium browsers only." (clauses 34–36); the comparison offers its two revisions (37). The Firefox spans carry no connection type and no script time, and no URL, host or browser name. Firefox views were checked in the Live tab as served to the built-in Chromium pane; Playwright's Firefox build would not start on this Mac. Seen while testing: a page span whose page loaded more than an hour before it is sent was dropped by the relay's age limit while its children were kept (a tab reused for an hour); fixed in T14.

14. [x] T14 Send a screen view left open before the relay's age limit
    - files: `resources/browser.js`, `tests/browser.test.mjs`, `docs/installation.md` in developer-assistant-otel-core
    - covers: browser-profiling-evidence#F4-F5
    - done when: `node --test tests/browser.test.mjs` passes, including a view left open for 3 hours with and without the timer firing
    - proof: `node --test tests/browser.test.mjs` (7 passed) in developer-assistant-otel-core @ 533a765

13. [ ] T13 `npm run build` and the full API test suite in their usual environments.
    - progress (2026-12-19): `npm run build` passes @ ff51370. The full API suite in the `api-python-api` image fails the same 25 tests with the same 8 collection errors on this branch and on release.1.7.0 (services the image runs without); this branch adds 4 passing tests and 1 skip.

## Acceptance Criteria

- A slow tap in Firefox shows one interaction with its type and three phases.
- `performance.measure('app:grid.render', …)` shows under its screen view, and a measure without the prefix does not.
- A screen with several poor views is listed above a busier screen with none.
- Comparing two revisions marks a screen whose LCP p75 rose 30% with 40 and 50 views as regressed, and a screen with 5 views as too few.
- Third-party counts appear in Chrome and Firefox; script split appears in Chrome and shows the Chromium-only note in Firefox.
- FCP and TTFB are stored and shown.
- No stored browser span holds a URL, host name, selector or user agent.

## Verification

- Core package: `node --test tests/browser.test.mjs` and `php tests/browser-telemetry-test.php`.
- API: `pytest tests/test_browser_screens.py`, then the existing runtime tests.
- Web: `npx tsx --test tests/uiMap.test.ts`, `npm run lint`, `npm run build`.
- Collector: rebuild `devassistant/otelcol-runtime` and confirm it starts with the changed config.
- Privacy: query stored browser spans after T12 and confirm only the listed attributes are present.
