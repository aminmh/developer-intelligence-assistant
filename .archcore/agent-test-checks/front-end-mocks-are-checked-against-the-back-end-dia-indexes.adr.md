---
title: "Front-End Test Mocks Are Checked Against the Back End DIA Indexes, and Fixtures Come From Its Recordings"
status: accepted
tags:
  - "frontend"
  - "regression"
  - "agent-tools"
---

## Context

Agent-written front-end tests nearly always fake the API: MSW handlers, `jest.mock` or `vi.mock` of an API client, Playwright `page.route`, Cypress `cy.intercept`, axios-mock-adapter or JSON fixtures. Those tests pass whatever the back end does, so they keep passing after it changes. An agent working in the front-end repo invents the mocked responses from what it sees there. DIA indexes the back end too: contract attachments link a `consumer` to a `provider`, the UI map knows which components call which operation and which pages render them (@.archcore/frontend-assist/contract-conformance-findings.spec.md clause 14), and baseline replay records the provider's real responses. The UI map skips test files today, and runtime telemetry keeps no response bodies.

## Decision

1. The `javascript` provider of `test_assertions` also reads API mocks from test files: method, address, status and shape (field names and JSON types, never values).
2. Each mock's shape is compared with the provider: with the contract version the consumer attachment resolves to (`mock_drift`, `confirmed`). With no contract the comparison is skipped, and the report says why. Without a contract, a consumer and provider are paired only by an operator-set project link, and addresses are matched to routes by method and path.
3. When a provider revision changes a response, the contract change event lists the consumer mocks it made stale, so the VS Code extension can warn on the mock lines.
4. `expectation_changed` on a provider route is judged with the consumer: still reading the old field or mocking the old shape raises it to `confirmed`; mocks or page snapshots that changed to match in the same window mark a coordinated behavior change. Both need a person's acceptance.
5. The consumer window is the consumer revisions that were newest when the provider's base and candidate revisions were indexed.
6. (Removed 2026-12-30: `api_fixtures`, which built fixtures from the provider's recordings. @.archcore/regression/upgrade-baselines-and-recorded-fixtures-are-removed.adr.md.)

## Alternatives

- **Check mocks against the consumer's own TypeScript types.** Easy, but the types were written on the same side as the mocks and drift with them.
- **Compare response values, not only shapes.** Values come from the developer's database copy and change between baselines; comparing them would flag almost every mock.
- **Let the agent call the real back end in front-end tests.** The most faithful, but it needs a running provider in every front-end test run, which teams avoid for speed and isolation.
- **Generate fixtures with a model from the contract.** Rejected: invented examples are what drifts.

## Consequences

- Front-end suites whose projects share a contract stop passing silently after back-end changes.
- Mocks built at run time (a factory that assembles responses) cannot be read; they are listed as unresolved.
- The other side's newest ready revision may lag behind the one about to ship; findings name the revision they compared with.
- Accepted by the user 2026-12-19.
- 2026-12-30, amending decisions 2 and 6 at the user's request: recordings are no longer compared with mocks or turned into fixtures (@.archcore/regression/upgrade-baselines-and-recorded-fixtures-are-removed.adr.md).
