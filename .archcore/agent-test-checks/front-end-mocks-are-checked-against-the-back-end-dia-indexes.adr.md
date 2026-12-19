---
title: "Front-End Test Mocks Are Checked Against the Back End DIA Indexes, and Fixtures Come From Its Recordings"
status: draft
tags:
  - "frontend"
  - "regression"
  - "agent-tools"
---

## Context

Agent-written front-end tests nearly always fake the API: MSW handlers, `jest.mock` or `vi.mock` of an API client, Playwright `page.route`, Cypress `cy.intercept`, axios-mock-adapter or JSON fixtures. Those tests pass whatever the back end does, so they keep passing after it changes. An agent working in the front-end repo invents the mocked responses from what it sees there. DIA indexes the back end too: contract attachments link a `consumer` to a `provider`, the UI map knows which components call which operation and which pages render them (@.archcore/frontend-assist/contract-conformance-findings.spec.md clause 14), and baseline replay records the provider's real responses. The UI map skips test files today, and runtime telemetry keeps no response bodies.

## Decision

1. The `javascript` provider of `test_assertions` also reads API mocks from test files: method, address, status and shape (field names and JSON types, never values).
2. Each mock's shape is compared with the provider: with the contract version the consumer attachment resolves to (`mock_drift`, `confirmed`), or, with no contract, with the provider's newest baseline recording of that route (`probable`). Without a contract, a consumer and provider are paired only by an operator-set project link, and addresses are matched to routes by method and path.
3. When a provider revision changes a response, the contract change event lists the consumer mocks it made stale, so the VS Code extension can warn on the mock lines.
4. `expectation_changed` on a provider route is judged with the consumer: still reading the old field or mocking the old shape raises it to `confirmed`; mocks or page snapshots that changed to match in the same window mark a coordinated behavior change. Both need a person's acceptance.
5. The consumer window is the consumer revisions that were newest when the provider's base and candidate revisions were indexed.
6. `api_fixtures` builds an MSW handler file and JSON fixtures from the provider's recordings for the operations a consumer calls. It is mechanical generation, like characterization tests; operations with no recording are listed as missing, never invented. It keeps only the `Content-Type` header and needs read access to both projects.

## Alternatives

- **Check mocks against the consumer's own TypeScript types.** Easy, but the types were written on the same side as the mocks and drift with them.
- **Compare response values, not only shapes.** Values come from the developer's database copy and change between baselines; comparing them would flag almost every mock.
- **Let the agent call the real back end in front-end tests.** The most faithful, but it needs a running provider in every front-end test run, which teams avoid for speed and isolation. Recorded fixtures give real shapes without it.
- **Generate fixtures with a model from the contract.** Rejected: invented examples are what this decision replaces.

## Consequences

- Front-end agents get real response shapes, and front-end suites stop passing silently after back-end changes.
- Recorded fixtures carry values from the developer's database copy into another project, so they need read access to both projects; teams that record on real data should record on a cleaned copy.
- Mocks built at run time (a factory that assembles responses) cannot be read; they are listed as unresolved.
- The other side's newest ready revision may lag behind the one about to ship; findings name the revision they compared with.
- Proposed 2026-12-19; `draft` until the user accepts it.
