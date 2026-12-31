---
title: "\"Before an Upgrade\" and Recorded Fixtures Are Removed; Replay Stays Inside a Check"
status: accepted
tags:
  - "agent-tools"
  - "api"
  - "frontend"
  - "regression"
---

## Context

"Before an upgrade" let a developer record the responses of the current version before changing it, without a candidate revision. It ranked routes by risk and by the packages they use, and saved the recording for later checks of the same base. It was a separate manual flow next to the regression check, which already records the base version, replays the candidate and generates tests.

Two other features read those saved recordings: `api_fixtures` (an MSW handler file for front ends) and the comparison of front-end mocks with a recording when no API contract exists.

On 2026-12-30 the user asked to remove "Before an upgrade", and chose "Remove all, and fixtures too".

## Decision

1. The saved upgrade baseline is removed as a whole: its panel, its `/baselines` routes, its route ranking, its store methods, and the PHP `package_usage` capability that only the ranking read.
2. `api_fixtures` is removed from the IDE API and the MCP adapter, with `write_to`.
3. A front-end mock is compared with the API contract only. With no contract, the report says the comparison was skipped and why.
4. Record, replay and test download stay inside a regression check (@api/Python-Service/app/regression/replay.py). A check compares its candidate with its own recording only. An upgrade is compared by checking the two revisions and recording the base version there.

## Alternatives

- **Hide the panel and keep the back end.** Nothing would create new recordings, so `api_fixtures` would answer "nothing recorded" for every new project.
- **Keep `api_fixtures` on the recordings of a regression check.** Those recordings belong to one pair of revisions and expire with it, so a front end would get responses of an arbitrary old check.

## Consequences

- Outdated front-end mocks are found only when the two projects share a contract.
- Rows in the table `regression_baselines` of existing installs stay on disk and are not read. Saved recordings leave through the 30-day retention of @api/Python-Service/app/regression/recordings.py, which covers every folder of a project.
- Clauses 23, 36 and 44-46 of @.archcore/agent-test-checks/agent-written-test-checks.spec.md no longer apply, nor do decisions 2 (recordings) and 6 of @.archcore/agent-test-checks/front-end-mocks-are-checked-against-the-back-end-dia-indexes.adr.md.
