---
title: "Front Ends Get Playwright Page Tests That Pin the Accessibility Tree"
status: accepted
tags:
  - "frontend"
  - "regression"
---

## Context

A single-page app (Angular, React, Vue) answers every path with the same HTML, so recording and replaying HTTP shows nothing about what a change did to a page. The UI map (@api/Python-Service/app/projects/ui_source/ui_map.py) already reads each front end's routes. The app must not run a browser against the developer's app.

## Decision

1. Front-end plugins provide `PAGE_ROUTES` from the UI map; redirects and catch-alls are left out.
2. The test bundle gets one Playwright file (@api/Python-Service/app/regression/pages.py) that opens each page without parameters and compares `body`'s accessibility tree, the response status class and uncaught page errors with snapshots Playwright writes on the base version (`--update-snapshots`).
3. The file's header tells the developer to record on base, run once more on base (it must pass, or the page is unstable), then run on the change.
4. Pages with parameters are listed as not covered with the parameters they need.

## Alternatives

- **Screenshots (`toHaveScreenshot`).** Catch styling changes too, but fonts and rendering differ between machines and runs. Rejected as the default; a developer can add them.
- **The app records snapshots itself.** Rejected by the no-execution rule.

## Consequences

- Needs Playwright 1.49 or later (`Locator.ariaSnapshot()`); verified on 1.49.1 and 1.66.1 with a Vite React app.
- Pages that show live data, the time or animations fail the second base run; the header says to remove or mask those tests.
- Proposed 2026-12-19; `draft` until the user accepts it.
