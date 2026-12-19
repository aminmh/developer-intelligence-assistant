---
title: "JavaScript Characterization Tests Use node:test and fetch Against the Running App"
status: accepted
tags:
  - "regression"
---

## Context

Laravel, Symfony and Python templates call the app in process with the framework's test client. JavaScript projects vary far more: Jest or Vitest or Mocha, TypeScript through ts-jest, SWC or Babel, CommonJS or ES modules, and an app that may or may not be exported without starting a server. A template that imports the app must guess all of that, and a wrong guess fails before any assertion runs. The regression check already needs the developer to run the base version for replay.

## Decision

1. JavaScript back-end templates (Express, NestJS, Next.js) write `tests/characterization/<Name>.test.mjs` using Node's built-in `node:test` and `fetch`, against `BASE_URL` (default: the port the plugin found in `listen(...)` or the framework default).
2. Requests send the Accept header replay sent and do not follow redirects (spec clause 11).
3. The tests sit in one `describe` block named after the bundle, because node:test's JUnit report carries neither file nor class (spec clause 13).

## Alternatives

- **Jest or Vitest with supertest in process.** Closer to the project's own suite, but it needs per-project transform and module setup to import the app. Kept as a later option for projects whose runner the plugin can read reliably.
- **One template per runner.** Rejected for now: more templates to verify for little gain, since the tests only describe HTTP behavior.

## Consequences

- Node 18 or later is the only requirement; the same file works for JavaScript and TypeScript projects.
- The developer starts the app for the tests, on a copy of the recorded database, as for replay.
- Verified on express 4.21.2 and 5.3.0, @nestjs/core 10.4.22 and 11.2.14, next 14.2.35 and 15.5.31 (Node 22), with scripts/javascript_templates_live_check.py.
- Proposed 2026-12-19; `draft` until the user accepts it.
