---
title: "Run the Release Gate Without a CI File"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Goal

Implement @.archcore/release/release-gate-automation.spec.md. A developer connects the repository (Git source plus webhook), marks "release-gate/production" as a required check, and accepts the rare finding through a link. DIA runs the check, keeps the baseline current and posts the status.

Baseline (2026-12-05, `release.1.1.2` a2febe7):
- @api/Python-Service/app/release/auto.py starts checks on indexing, only for recorded baselines.
- Baselines are recorded only by a CI token or an operator (@api/Python-Service/app/release/store.py `record_baseline`).
- The deployment monitor reports running containers per environment (@api/Python-Service/app/telemetry/http.py `report_deployment_changes`).
- Webhooks handle push events only (@web/src/server/gitWebhookRoutes.ts, @web/src/server/codeQualityRoutes.ts).
- Only the CI step posts statuses (@ide/ci/release-gate/release-gate.sh).
- The gate result carries no link.
- @web/src/components/release/ReleaseGate.vue reads no URL parameters.

## Tasks

### Phase 1: Gate side (Python)

1. [x] T1 Start checks for telemetry-seen environments of Git-sourced projects and queue their statuses

   - files: @api/Python-Service/app/release/auto.py @api/Python-Service/app/release/store.py @api/Python-Service/app/tests/test_release_automation.py
   - covers: release-gate-automation#1-3
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_automation.py -k on_index` passes
   - proof: `pytest tests/test_release_automation.py -k on_index` @ 41bbe96

2. [x] T2 Record the deployment monitor's single running commit as the environment's baseline

   - files: @api/Python-Service/app/release/auto.py @api/Python-Service/app/telemetry/http.py @api/Python-Service/app/tests/test_release_automation.py
   - covers: release-gate-automation#4, release-gate-automation#F1
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_automation.py -k monitor` passes
   - proof: `pytest tests/test_release_automation.py -k monitor` @ 41bbe96

3. [x] T3 Add panel and per-finding accept links to every gate answer

   - files: @api/Python-Service/app/release/http.py @api/Python-Service/app/tests/test_release_automation.py
   - covers: release-gate-automation#11-12
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_automation.py -k links` passes
   - proof: `pytest tests/test_release_automation.py -k links` @ 41bbe96

4. [x] T4 Serve the status queue with current outcomes and record posted statuses

   - files: @api/Python-Service/app/release/http.py @api/Python-Service/app/release/store.py @api/Python-Service/app/tests/test_release_automation.py
   - covers: release-gate-automation#7, release-gate-automation#14
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_automation.py -k queue` passes
   - proof: `pytest tests/test_release_automation.py -k queue` @ 41bbe96

### Phase 2: Web side

5. [x] T5 Post queued statuses with the Git source token and acknowledge each result

   - files: @web/src/server/releaseStatusPublisher.ts @web/src/server/codeQualityRoutes.ts @web/server.ts @web/tests/releaseStatusPublisher.test.ts
   - covers: release-gate-automation#8-10, release-gate-automation#F3
   - done when: `npx tsx --test tests/releaseStatusPublisher.test.ts` passes
   - proof: `npx tsx --test tests/releaseStatusPublisher.test.ts` @ 8d3d40e

6. [x] T6 Record baselines from GitHub deployment_status and GitLab Deployment Hook events

   - files: @api/Python-Service/app/release/http.py @web/src/server/codeQualityRoutes.ts @web/src/server/gitWebhookRoutes.ts @web/tests/gitWebhookRoutes.test.ts @web/tests/codeQualityGitSource.test.ts
   - covers: release-gate-automation#5-6, release-gate-automation#F2
   - done when: `npx tsx --test tests/gitWebhookRoutes.test.ts tests/codeQualityGitSource.test.ts` passes
   - proof: `npx tsx --test tests/gitWebhookRoutes.test.ts tests/codeQualityGitSource.test.ts` @ 8d3d40e

7. [x] T7 Open the linked gate and finding in the panel

   - files: @web/src/utils/releaseGate.ts @web/src/components/release/ReleaseGate.vue @web/tests/releaseGate.test.ts
   - covers: release-gate-automation#13
   - done when: `npx tsx --test tests/releaseGate.test.ts` passes and `npx vite build` succeeds
   - proof: `npx tsx --test tests/releaseGate.test.ts` @ 8d3d40e

### Phase 3: CI step, guide and verification

8. [x] T8 The CI step links to the gate it read; the README documents running without a CI file

   - files: @ide/ci/release-gate/release-gate.sh @ide/ci/release-gate/README.md
   - covers: release-gate-automation#11
   - done when: `python3 -m unittest ide/ci/release-gate/test_release_gate_step.py` passes
   - proof: `python3 -m unittest ide/ci/release-gate/test_release_gate_step.py` @ 65f17c4

9. [ ] T9 Run the acceptance criteria against a real GitHub or GitLab repository with a status-scoped token

   - done when: a new commit gets a `release-gate/production` status from DIA without a CI file, and a deployment event moves the baseline
   - proof: —

## Acceptance Criteria

- Without any CI file, a new commit on a Git-sourced project with a running deploy gets a `release-gate/production` status, which turns success or failure when the check finishes.
- After a GitHub or GitLab deployment succeeds, the environment's baseline is the deployed commit.
- The status links to the gate; a "needs acceptance" finding opens with its accept form, and only an operator in a browser session can accept.
- A missing or read-only token leaves statuses queued with `token_lacks_access`. Nothing else fails.
- Python release and regression suites, web route tests, `npm run lint` and `npx vite build` show no new failures.

## Dependencies

- @.archcore/release/dia-posts-gate-statuses-with-the-git-source-token.adr.md
- @.archcore/release/release-readiness-gate.spec.md
- @.archcore/release/projects-have-ci-tokens-that-never-accept.adr.md: acceptances stay in the browser.
- Hazard: automatic baselines from the monitor overwrite a hand-recorded baseline → only when exactly one commit runs (F1), recorded as `deployment-monitor` so the panel shows who set it.
- Hazard: statuses from DIA and from the CI step race → same context, newest wins; both reflect the same gate.

## Declared Delta

- create spec release-gate-automation
- create adr dia-posts-gate-statuses-with-the-git-source-token
- change spec release-readiness-gate — clause 24 also covers telemetry-seen environments of Git-sourced projects; the gate answer gains links
