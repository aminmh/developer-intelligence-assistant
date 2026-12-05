---
title: "Implement the Release Readiness Gate"
status: accepted
tags:
  - "api"
  - "code-quality"
---

## Goal

Give a CI job and a coding agent one enforceable answer for "may this commit replace what runs in this environment", for one project. The answer is built from regression check evidence the app already produces. This is the single-project slice of @prompts/dia-release-intelligence-plan.md. The multi-project parts of that plan wait for the organization platform.

## Tasks

### Phase 1: Gate core in the Python service

1. [x] T1 Store finding acceptances with user, reason, finding, check and expiry

   - files: @api/Python-Service/app/release/__init__.py @api/Python-Service/app/release/store.py @api/Python-Service/app/tests/test_release_store.py
   - covers: release-readiness-gate#16
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_store.py -k test_acceptance_recorded_with_expiry` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_store.py -k test_acceptance_recorded_with_expiry` @ 90062ea

2. [x] T2 Resolve the baseline from the request, a recorded baseline or the running deployment

   - files: @api/Python-Service/app/release/baseline.py @api/Python-Service/app/release/store.py @api/Python-Service/app/tests/test_release_baseline.py
   - covers: release-readiness-gate#2-4, release-readiness-gate#20, release-readiness-gate#F2-F3
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_baseline.py -k test_baseline_precedence_and_ambiguity` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_baseline.py -k test_baseline_precedence_and_ambiguity` @ d4be796

3. [x] T3 Derive findings with confidence and effect from a regression check report

   - files: @api/Python-Service/app/release/gate.py @api/Python-Service/app/tests/test_release_gate.py
   - covers: release-readiness-gate#7-12
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_gate.py -k test_finding_effects_by_source` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_gate.py -k test_finding_effects_by_source` @ 0c9b7d5

4. [x] T4 Compute outcome, check statuses and stable finding ids from findings and acceptances

   - files: @api/Python-Service/app/release/gate.py @api/Python-Service/app/tests/test_release_gate.py
   - covers: release-readiness-gate#13-15, release-readiness-gate#18-19, release-readiness-gate#F4-F5, release-readiness-gate#F7-F8
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_gate.py -k "test_outcome_rules_and_expiry or test_check_statuses_and_incomplete or test_repeat_read_is_stable"` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_gate.py -k "test_outcome_rules_and_expiry or test_check_statuses_and_incomplete or test_repeat_read_is_stable"` @ c3d98e0

5. [x] T5 Serve the gate over HTTP, reusing or starting a static regression check

   - files: @api/Python-Service/app/release/http.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_release_gate.py
   - covers: release-readiness-gate#1, release-readiness-gate#5-6, release-readiness-gate#F1
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_gate.py -k "test_candidate_must_be_indexed or test_reuses_or_starts_static_check"` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_gate.py -k "test_candidate_must_be_indexed or test_reuses_or_starts_static_check"` @ 013df4e

6. [x] T6 Keep Sentry fields of changed and impacted symbols in regression check reports

   - files: @api/Python-Service/app/regression/service.py @api/Python-Service/app/tests/test_regression_check.py
   - covers: none
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_check.py -k test_static_evidence_keeps_sentry_fields` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_check.py -k test_static_evidence_keeps_sentry_fields` @ 60876f6

### Phase 2: Web and IDE surface

7. [x] T7 Record baselines and accept findings over HTTP in the Python service

   - files: @api/Python-Service/app/release/http.py @api/Python-Service/app/tests/test_release_gate.py
   - covers: none (HTTP surface of release-readiness-gate#16 and #20, proven at the store by T1 and T2)
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_gate.py -k test_baseline_and_acceptance_routes` passes
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_gate.py -k test_baseline_and_acceptance_routes` @ 63c2bdc

8. [x] T8 Serve the gate to IDE tokens, letting only personal tokens start a check

   - files: @web/src/server/ideRoutes.ts @web/server.ts @web/tests/ideRoutes.test.ts
   - covers: release-readiness-gate#17
   - done when: `npx tsx --test --test-name-pattern="ide token reads gate but cannot start for a teammate" tests/ideRoutes.test.ts` in @web/ passes
   - proof: `npx tsx --test --test-name-pattern="ide token reads gate but cannot start for a teammate" tests/ideRoutes.test.ts` @ 2529dfd

9. [x] T9 Record baselines and acceptances from operator browser sessions; refuse IDE tokens

   - files: @web/src/server/releaseGateRoutes.ts @web/server.ts @web/tests/releaseGateRoutes.test.ts
   - covers: release-readiness-gate#F6
   - done when: `npx tsx --test tests/releaseGateRoutes.test.ts` in @web/ passes ("ide token reads gate but cannot accept")
   - proof: `npx tsx --test tests/releaseGateRoutes.test.ts` @ c27104b

### Phase 3: Operator screens and the CI guide

10. [x] T10 Release gate panel beside the regression check: read a gate, accept findings, record baselines

    - files: @web/src/components/release/ReleaseGate.vue @web/src/utils/releaseGate.ts @web/src/components/CodeQualityView.vue @web/tests/releaseGate.test.ts
    - covers: none (operator screens for release-readiness-gate#16 and #20 through the T9 routes)
    - done when: `npx tsx --test tests/releaseGate.test.ts` in @web/ passes
    - proof: `npx tsx --test tests/releaseGate.test.ts` @ c9a2298

11. [x] T11 Publish a release gate guide with a CI job example and agent instructions

    - files: no repository target found; the `gh-pages` branch of the user guide (`release-gate.html`, `index.html`, the topics menu of every page)
    - covers: none
    - done when: `curl -sf https://aminmh.github.io/developer-intelligence-assistant/release-gate.html` returns the page
    - proof: `curl -sf https://aminmh.github.io/developer-intelligence-assistant/release-gate.html` @ 1047151

### Phase 4: Fewer developer inputs

Goal: a developer adds one CI line and one secret, and opens the app only to accept a finding. Built on the monorepo branch `feature/release-readiness-gate` (pull request #22); published as pull request #23, stacked on it.

12. [x] T12 One-line CI step that infers project, commit and environment

    - files: @ide/ci/release-gate/release-gate.sh @ide/ci/release-gate/action.yml @ide/ci/release-gate/gitlab-ci.yml @ide/ci/release-gate/test_release_gate_step.py
    - covers: release-readiness-gate#21-22, release-readiness-gate#F10
    - done when: `python3 -m unittest ide/ci/release-gate/test_release_gate_step.py` passes
    - proof: `python3 -m unittest ide/ci/release-gate/test_release_gate_step.py` @ 2f1b457

13. [x] T13 Project CI tokens: issue, check, and limit to gate read, check start, baseline record

    - files: @web/src/server/oidcAuth.ts @web/src/server/ideRoutes.ts @web/server.ts @web/src/components/config/IdeTokensCard.vue @web/tests/ideRoutes.test.ts
    - covers: release-readiness-gate#F9
    - done when: `npx tsx --test --test-name-pattern="ci token" tests/ideRoutes.test.ts` in @web/ passes
    - proof: `npx tsx --test --test-name-pattern="ci token" tests/ideRoutes.test.ts` @ 7f342b0

14. [x] T14 Record the deployed commit from CI after a deploy

    - files: @web/src/server/ideRoutes.ts @ide/ci/release-gate/release-gate.sh @ide/ci/release-gate/action.yml @ide/ci/release-gate/gitlab-ci.yml @web/tests/ideRoutes.test.ts @ide/ci/release-gate/test_release_gate_step.py
    - covers: release-readiness-gate#23
    - done when: `npx tsx --test --test-name-pattern="ci token records the deployed commit" tests/ideRoutes.test.ts` in @web/ passes
    - proof: `npx tsx --test --test-name-pattern="ci token records the deployed commit" tests/ideRoutes.test.ts` @ 7f342b0

15. [x] T15 Publish the outcome as a commit status linking to the panel

    - files: @ide/ci/release-gate/release-gate.sh @ide/ci/release-gate/test_release_gate_step.py
    - covers: release-readiness-gate#26
    - done when: `python3 -m unittest ide/ci/release-gate/test_release_gate_step.py -k commit_status` passes
    - proof: `python3 -m unittest ide/ci/release-gate/test_release_gate_step.py -k commit_status` @ 2f1b457

16. [x] T16 Carry acceptances forward to new candidates against the same baseline

    - files: @api/Python-Service/app/release/gate.py @api/Python-Service/app/release/store.py @api/Python-Service/app/release/http.py @api/Python-Service/app/tests/test_release_gate.py
    - covers: release-readiness-gate#25
    - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_gate.py -k test_acceptance_carries_to_new_candidate` passes
    - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_gate.py -k test_acceptance_carries_to_new_candidate` @ 960019d

17. [x] T17 Start a static check against each baseline when a commit is indexed

    - files: @api/Python-Service/app/release/auto.py @api/Python-Service/app/release/store.py @api/Python-Service/app/index/indexing_service.py @api/Python-Service/app/telemetry/source.py @api/Python-Service/app/tests/test_release_gate.py
    - covers: release-readiness-gate#24
    - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_gate.py -k test_indexed_commit_starts_baseline_checks` passes
    - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_gate.py -k test_indexed_commit_starts_baseline_checks` @ 960019d

### Phase 5: The gate in the editor and replay from previews

Covers: none (gate status in the VS Code extension; preview deployments registered as replay targets); expand when Phase 4 is proven.

## Waiting on

- A project whose environment reports running deployments, and a CI pipeline that can call `/api/ide`, for the pilot (owner: user).

## Acceptance Criteria

- Every check in the spec's check map passes.
- On pizza-builder, a candidate that removes a response property reads `block`. After the property is restored and re-indexed, the same request reads `pass`.
- An agent using a personal IDE token can read a gate and its findings, but cannot record an acceptance.

## Dependencies

- @.archcore/regression/implement-regression-check.plan.md: the gate reads its reports and starts static checks.
- @.archcore/agent-tools/implement-change-impact-analysis.plan.md: impact coverage decides `incomplete`.
- @.archcore/runs/analysis-run-store.plan.md: a started check runs as a regression run in the shared store.
- @.archcore/runtime-telemetry/sentry-runtime-evidence.plan.md: Sentry issues on changed symbols give advisory findings.
- @.archcore/frontend-assist/frontend-developer-assistance.plan.md: the IDE token surface and contract change classification.
- @.archcore/platform/organization-platform-later.plan.md: multi-project releases, version skew and post-deployment monitoring start only after it.

## Declared Delta

- create adr release-gate-blocks-only-on-confirmed-findings
- create spec release-readiness-gate
- create plan implement-release-readiness-gate
- none spec regression-check (read as evidence, unchanged)
- none plan organization-platform-later (the multi-project phases of the source plan stay deferred under it)

## Clarifications

- 2026-11-30 (Phase 4): the user approved the plan and asked to cut developer input to one CI line and one secret. Phase 4 needs a new decision (@.archcore/release/projects-have-ci-tokens-that-never-accept.adr.md) and spec clauses 21–26 and F9–F10. T12 starts first.
- 2026-11-30 (Phase 4, built): choices made while building it:
  - A CI token is a teammate-style token for one project with a `ci` flag, so the existing rule applies: it works only while its creator can access the project, and it starts checks only while its creator may operate it. Besides the gate and baselines it may call project matching, which the CI step needs.
  - Clause 24 counts only recorded baselines: a project whose deployments are only seen by the runtime monitor spends no automatic checks. One active check per project still holds, so a busy project is reported and the next gate read starts the rest.
  - Clause 25 binds an acceptance to an `acceptance_key` (category and evidence, without the check) and the check's baseline revision.
  - The commit status is posted only when a GitHub or GitLab token is available, and a status that cannot be posted never fails the step.
  - `test_indexing_service.py::test_parse_and_index_cleans_workspace_and_delegates` fails on the base branch too (a symbol-export usage error), unrelated to this phase.

- 2026-11-30 (Phase 3): the panel sits below the regression check in Code Quality → Regression; T10 also typed the optional start header in @web/src/server/releaseGateRoutes.ts. T11's proof commit is on the `gh-pages` branch of the GitHub repository, not in the local clones; the page carries a "New after Release 1.0" note until the feature is merged.

- 2026-11-30 (T8): committed after two of the user's in-progress features were carved out of the working tree and committed on their own, each tested on a clean checkout: the shared Semgrep engine with the regression rule diff (api `3116fde`; the chat tools in `agent_tools/static_rules.py` stay uncommitted), and IDE tokens for teammates (web `05f81fa`). T8 adds `canOperateProject` to the IDE dependencies itself; the user's uncommitted contract draft routes use it too. The local `api/` and `web/` clones do not share history with `release.1.0`; the eventual pull request is rebuilt onto `release.1.0`.

- 2026-11-30 (Phase 2): the web checks name a test file with `npx tsx --test` instead of `npm test`. The `npm test` glob `tests/**/*.test.ts` runs only 3 tests in this shell, and `tests/runtimeSchema.test.ts` has 9 failures unrelated to this plan. Session routes live under `/api/release/projects/:projectId/` (`gate`, `baselines/:environment`, `acceptances`). The shared `COMMIT_SHA` and `ENVIRONMENT` patterns live in @web/src/server/releaseGateRoutes.ts, so T9 stands on its own; `ideRoutes.ts` imports them. Only blocking or advisory findings are refused for acceptance (409); a person never lifts a block.

- 2026-11-30 (T6): the report keeps `sentry_errors` on changed and impacted symbols and the impact engine's `sentry` status.

- 2026-11-30 (T5): the route answers 200 with an outcome for every resolvable request; malformed commits or environments get 422. The web server signals a caller that may start a check with the header `x-release-can-start: true`, which it never sets for teammate tokens. The gate reads the newest `done` check of the revision pair, else the newest pending or running one, else the newest failed one; it never retries a failed check on its own. Further `incomplete` reasons: `baseline_not_indexed`, `check_missing`, `check_busy`, `check_unavailable`. The spec's Python routes for baselines and acceptances became T7.

- 2026-11-30 (T4): two outcome rules the spec leaves open, decided in `evaluate`:
  - A confirmed blocker returns `block` even when impact coverage is unavailable or a check could not run. Neither outcome passes, and `block` names the concrete cause.
  - When the Semgrep rule diff is unavailable and nothing blocks, the gate returns `incomplete` with reason `static_rules_unavailable`. A check that alone can block but did not run must not let the gate pass ("missing evidence never yields `pass`"). The contract diff cannot report "unavailable" today: `contract_changes` returns an empty list when the contract store cannot be read.
  - The `runtime` check reads the report's `sentry` field, which T6 passes through.

- 2026-11-30 (T3): `static_evidence` in @api/Python-Service/app/regression/service.py copied only selected keys of changed and impacted symbols, so the impact engine's `sentry_errors` never reached a regression report. T6 fixed it.

- 2026-11-30: scoped from @prompts/dia-release-intelligence-plan.md at the user's request. Deferred:
  - multi-repository manifests
  - deployment and configuration checks
  - test intelligence
  - post-deployment monitoring
  - rollout control
  - a separate MCP server
