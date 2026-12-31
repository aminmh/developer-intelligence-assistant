---
title: "Test Results Are Ingested as Evidence; DIA Never Runs Project Tests"
status: accepted
tags:
  - "api"
  - "code-quality"
---

## Context

@docs/Agent-Independent Engineering Intelligence Platform.md (§3.5, Phase 8) lists "execute tests" and "test orchestration" under independent verification. @.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md decided that the app never builds, starts or executes project code. Running tests inside DIA would need per-language images, project dependencies and a security review.

## Decision

- DIA keeps the no-execution rule. It never runs project tests.
- For each verification, DIA lists the tests that reach changed production code (impact walk, `TestRecord` references) as `tests_to_run`.
- The agent or CI uploads results as JUnit XML for one verification. DIA binds them to the candidate revision and its tree signature.
- A failing uploaded test that covers changed code is confirmed evidence. A missing upload leaves tests `not_run`, never passed.

Decided by the user on 2026-12-04 ("Ingest test results").

## Alternatives Considered

- **Isolated test runner (worker container).** Rejected for now: it reverses a recorded decision and needs per-language sandboxes. It can come back as its own decision.
- **Leave tests out.** Rejected: test results are the strongest evidence an agent can bring.

## Consequences

- Uploaded results are only as trustworthy as their source. The report names who uploaded them (user or token) and when.
- JUnit XML is one format across PHPUnit, Pest, Jest, Vitest and pytest. Other formats need a converter.
- Extends @.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md without changing it.
