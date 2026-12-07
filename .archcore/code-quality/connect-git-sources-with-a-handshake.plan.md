---
title: "Connect Git Sources With a Handshake and Per-Source Webhook Secrets"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
  - "security"
---

## Goal

Implement @.archcore/code-quality/git-source-handshake.spec.md. An operator sets up a repository's webhook from the Git source tab, and the tab proves each link works, without editing server environment files.

Baseline (2026-12-07, `release.1.2.1` 512afe3):
- GitLab webhooks verify one environment secret, `GIT_GITLAB_WEBHOOK_SECRET` (@web/src/server/gitWebhookRoutes.ts); GitHub uses `CODE_QUALITY_GITHUB_WEBHOOK_SECRET` (@web/src/server/codeQualityRoutes.ts).
- `git_sources` rows hold repository, branch, credential id and sync state, no webhook fields (@api/Python-Service/app/telemetry/registry.py).
- The tab can inspect a URL, save a source, save a token and sync (@web/src/components/code-quality/GitSourceSetup.vue); nothing checks the webhook.
- No encryption helper exists in the API or the web server.

## Tasks

### Phase 1: Per-source secrets and verification

1. [x] T1 Generate, store and replace per-source webhook secrets as a hash or an encrypted copy

   - files: @api/Python-Service/app/telemetry/webhook_secrets.py @api/Python-Service/app/telemetry/registry.py @api/Python-Service/app/tests/test_git_webhook_secrets.py
   - covers: git-source-handshake#1-2, git-source-handshake#4, git-source-handshake#F5
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_git_webhook_secrets.py` passes
   - proof: `pytest tests/test_git_webhook_secrets.py` @ a9f3c4e

2. [x] T2 Add the secret routes and return the source secret to the webhook target lookup

   - files: @api/Python-Service/app/telemetry/http.py @api/Python-Service/app/tests/test_git_webhook_secrets.py
   - covers: git-source-handshake#3, git-source-handshake#8
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_git_webhook_secrets.py -k routes` passes
   - note: also fixes the target lookup for GitLab, which accepted only GitHub `owner/name`, so a GitLab push naming its project by `web_url` never found its source
   - proof: `pytest tests/test_git_webhook_secrets.py -k routes` @ 4e75098

3. [x] T3 Verify GitLab webhooks with the named source's hash, falling back to the environment secret

   - files: @web/src/server/gitWebhookRoutes.ts @web/tests/gitWebhookRoutes.test.ts
   - covers: git-source-handshake#5, git-source-handshake#7, git-source-handshake#F1
   - done when: `npx tsx --test tests/gitWebhookRoutes.test.ts` passes "verifies with the source secret"
   - proof: `npx tsx --test tests/gitWebhookRoutes.test.ts` @ 09a4948

4. [x] T4 Verify GitHub webhook signatures with the named source's secret, falling back to the environment

   - files: @web/src/server/codeQualityRoutes.ts @web/tests/codeQualityGitSource.test.ts
   - covers: git-source-handshake#6-7
   - done when: `npx tsx --test tests/codeQualityGitSource.test.ts` passes "verifies with the source secret"
   - proof: `npx tsx --test tests/codeQualityGitSource.test.ts` @ 425ab91

5. [x] T5 Generate and regenerate the secret from the Git source tab, shown once

   - files: @web/src/server/codeQualityRoutes.ts @web/src/components/code-quality/GitSourceSetup.vue @web/tests/codeQualityGitSource.test.ts
   - covers: git-source-handshake#3-4
   - done when: `npx tsx --test tests/codeQualityGitSource.test.ts` passes "returns a new secret once"
   - note: `npm run lint`, `vue-tsc` and `npx vite build` pass; the tab is not checked in a browser yet
   - proof: `npx tsx --test tests/codeQualityGitSource.test.ts` @ 0a0eccd

### Phase 2: Handshake, registration and delivery

Expanded 2026-12-07 from `feature/git-source-handshake` at 0a0eccd.

6. [x] T6 Store the webhook address setting and validate it as an absolute URL

   - files: @api/Python-Service/app/telemetry/registry.py @api/Python-Service/app/telemetry/http.py @web/src/server/codeQualityRoutes.ts @api/Python-Service/app/tests/test_git_webhook_secrets.py
   - covers: git-source-handshake#16
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_git_webhook_secrets.py -k address` passes
   - note: changing it is allowed to global administrators only, since it moves every project's webhooks
   - proof: `pytest tests/test_git_webhook_secrets.py -k address` @ cf04b94

7. [x] T7 Check repository access and status-write scope with the saved Git source token

   - files: @web/src/server/gitHandshake.ts @web/src/server/codeQualityRoutes.ts @web/tests/gitHandshake.test.ts
   - covers: git-source-handshake#9-10, git-source-handshake#F2
   - done when: `npx tsx --test tests/gitHandshake.test.ts` passes "checks repository and status scope"
   - proof: `npx tsx --test tests/gitHandshake.test.ts` @ 0f06863

8. [x] T8 Register or update one webhook per source through the provider API

   - files: @web/src/server/gitHandshake.ts @api/Python-Service/app/telemetry/http.py @web/tests/gitHandshake.test.ts
   - covers: git-source-handshake#11-13, git-source-handshake#F3
   - done when: `npx tsx --test tests/gitHandshake.test.ts` passes "registers one webhook per source"
   - note: GitLab keeps only a hash, so registration makes a fresh secret, and stores it only after the provider accepts the hook
   - proof: `npx tsx --test tests/gitHandshake.test.ts` @ 90e4ff4

9. [x] T9 Request a provider test delivery and report whether it arrived in time

   - files: @web/src/server/gitHandshake.ts @web/tests/gitHandshake.test.ts
   - covers: git-source-handshake#14, git-source-handshake#F4
   - done when: `npx tsx --test tests/gitHandshake.test.ts` passes "waits for the test delivery"
   - proof: `npx tsx --test tests/gitHandshake.test.ts` @ e9ea6cc

10. [x] T10 Show each handshake step with its state, reason and fix in the Git source tab

   - files: @web/src/utils/gitHandshake.ts @web/src/components/code-quality/GitSourceSetup.vue @web/tests/gitHandshakeView.test.ts
   - covers: git-source-handshake#15
   - done when: `npx tsx --test tests/gitHandshakeView.test.ts` passes
   - note: `npm run lint`, `vue-tsc` and `npx vite build` pass; not checked in a browser yet
   - proof: `npx tsx --test tests/gitHandshakeView.test.ts` @ fa16c1d

## Waiting on

- A GitLab project and a GitHub repository where a token may manage webhooks, reachable at the webhook address, for the delivery check (owner: the user).

## Acceptance Criteria

- Two GitLab sources with different secrets each accept only their own secret; a source without one accepts the environment secret.
- A generated secret is never readable again through any route, log or response.
- From the Git source tab alone, an operator with a Maintainer `api` token reaches four passed handshake steps.
- A token without webhook rights gets manual settings, and the handshake still verifies delivery once the operator enters them.
- Python telemetry suites, web route tests, `npm run lint` and `npx vite build` show no new failures.

## Dependencies

- @.archcore/code-quality/git-webhook-secrets-are-per-source-and-set-up-by-a-handshake.adr.md
- @.archcore/release/dia-posts-gate-statuses-with-the-git-source-token.adr.md: the token the handshake reads.
- Hazard: registering a webhook changes the user's repository → only the explicit register request does it, and an existing hook with the same address is updated, never duplicated.
- Hazard: per-source lookup reads the repository from an unverified payload → an unknown repository answers 401 like a wrong secret, and only the matched source's secret is compared.
- Hazard: GitHub secrets are stored recoverably → encrypted with an app key that never leaves the API; without the key no GitHub secret is stored.

## Declared Delta

- create adr git-webhook-secrets-are-per-source-and-set-up-by-a-handshake
- create spec git-source-handshake
- create scenario git-source-handshake
- amend spec contract-change-notifications — clauses 24-25 verify the source's own secret, with the environment secret as fallback
- amend adr only-the-ide-api-is-exposed-through-a-gateway — the GitHub webhook path joins the public surface
