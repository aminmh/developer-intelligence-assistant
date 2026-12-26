---
title: "Git Source Handshake and Per-Source Webhook Secrets"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
  - "security"
---

## Purpose & Scope

Normative for connecting a Git source end to end from the Git source tab: a webhook secret per source, webhook verification with it, and a handshake that proves each link from the app to the provider and back. Decision: @.archcore/code-quality/git-webhook-secrets-are-per-source-and-set-up-by-a-handshake.adr.md.

Dependents: operators connecting a repository; the release gate automation and contract change notifications, which act on verified webhooks.

Covered: secret generation and storage, webhook verification, the webhook address setting, the handshake checks, webhook registration, the test delivery.

Not covered: what a verified push or deployment event triggers (@.archcore/release/release-gate-automation.spec.md, @.archcore/frontend-assist/contract-change-notifications.spec.md), the Git token's storage, providers other than GitHub and GitLab.

## Surface

- Python [assumption: names]: columns on `git_sources` in @api/Python-Service/app/telemetry/registry.py — `webhook_secret_sha256`, `webhook_secret_enc`, `webhook_secret_set_at`, `webhook_hook_id`, `webhook_verified_at`; secret handling in @api/Python-Service/app/telemetry/webhook_secrets.py [assumption: new].
- Python internal routes (internal secret only): `POST /telemetry/git/projects/{p}/webhook-secret` (user header; returns `secret`, `provider`, `set_at` once), `POST /telemetry/git/webhook-verified` (body `repository`); `GET /telemetry/git/webhook-target` takes a URL, `owner/name` or a stored `host/path` key and adds `provider` plus `secret_sha256` (GitLab) or `secret` (GitHub). The Git source status adds `webhook_secret_set_at` and `webhook_verified_at`, never the secret.
- Setting `git_webhook_base_url`: the address the provider calls; default `GIT_WEBHOOK_PUBLIC_URL`, else `WEB_ORIGIN`.
- Web session routes: `POST /api/code-quality/projects/:p/git-source/webhook-secret` (operators), `GET /api/code-quality/projects/:p/git-source/handshake` (project readers; sends nothing), `POST` of the same path (operators; sends a test delivery), `POST /api/code-quality/projects/:p/git-source/handshake/register` (operators), `GET` and `PUT /api/code-quality/git-webhook-address` (`PUT` for global administrators).
- Python: `PUT /telemetry/git/projects/{p}/webhook-secret` (body `secret`, `hook_id`) keeps the secret the web server just registered; `GET` and `PUT /telemetry/git/webhook-address` keep the address setting.
- Web: @web/src/server/gitWebhookRoutes.ts, @web/src/server/codeQualityRoutes.ts, @web/src/server/gitHandshake.ts [assumption: new], @web/src/components/code-quality/GitSourceSetup.vue.
- Handshake step: `name` (`repository`, `status_scope`, `webhook`, `delivery`), `state` (`passed`, `failed`, `unknown`, `skipped`), `reason`, `fix`.
- Provider calls [assumption]: GitLab `GET /projects/:id`, `GET /personal_access_tokens/self`, `GET|POST|PUT /projects/:id/hooks`, `POST /projects/:id/hooks/:hook_id/test/push_events`; GitHub `GET /repos/:o/:r`, `GET|POST|PATCH /repos/:o/:r/hooks`, `POST /repos/:o/:r/hooks/:id/pings`.

## Normative Behavior

1. WHEN an operator generates a GitLab webhook secret, the source service MUST store only its SHA-256.
2. WHEN an operator generates a GitHub webhook secret, the source service MUST store it encrypted with the app key.
3. WHEN a secret is generated, the web server MUST return it once and never return it again.
4. WHEN an operator regenerates a secret, the source service MUST replace the previous secret immediately.
5. WHEN a GitLab webhook arrives, the web server MUST compare the SHA-256 of `X-Gitlab-Token` with the named source's hash in constant time.
6. WHEN a GitHub webhook arrives, the web server MUST verify its signature with the secret of the source the payload names.
7. IF a source has no secret of its own, THEN the web server MUST verify with the provider's environment secret.
8. WHEN a verified webhook arrives for a source, the source service MUST record its arrival time as `webhook_verified_at`.
9. WHEN an operator starts the handshake, the web server MUST check repository access with the saved Git source token.
10. WHEN the handshake checks the token, the web server MUST report whether it can post commit statuses, or `unknown` when the provider cannot tell.
11. WHEN an operator requests registration and the token may manage webhooks, the web server MUST create or update the source's webhook.
12. WHEN the web server registers a webhook, the web server MUST set the source's secret, the webhook address and the push and deployment events, and on GitLab the merge request events.
13. IF the token may not manage webhooks, THEN the web server MUST return the address, events and secret instructions for a manual setup.
14. WHEN a webhook exists, the web server MUST request a provider test delivery and report whether it arrived.
15. WHEN the Git source tab opens, the web view MUST show each handshake step with its state, reason and fix.
16. WHEN an operator saves the webhook address, the settings service MUST accept only an absolute HTTP or HTTPS URL without credentials.

## Constraints & Invariants

- Only an explicit operator request registers or changes a webhook; saving a source never does.
- One webhook per source: a provider hook with the same address is updated, never duplicated.
- A secret never appears in logs, in later responses, or in gate and status data.
- The handshake stores no token; it reads the Git source token through the desktop helper per call, as sync does.
- The handshake calls only the source's own provider host.

## Failure Behavior

1. IF a payload names no configured repository and its token fails the environment secret, THEN the web server MUST answer 401.
2. IF the token is missing or the desktop helper is not running, THEN the web server MUST stop the handshake at `repository` with the reason.
3. IF the provider refuses webhook registration, THEN the web server MUST leave the source unchanged and return the provider's reason.
4. IF no test delivery arrives within 30 seconds, THEN the web server MUST mark `delivery` failed with the address used. [assumption: 30 s]
5. IF the app key is missing, THEN the source service MUST refuse to store a GitHub secret and say why.

## Conformance

Given a GitLab source whose token has the `api` scope and Maintainer access, When the operator generates a secret, registers the webhook and starts the handshake, Then all four steps pass and `webhook_verified_at` is set by the test delivery.

Check map: `test_git_webhook_secrets.py` (1-4, 8, 12, 16, F5), web `tests/gitWebhookRoutes.test.ts` (5, 7, F1), web `tests/codeQualityGitSource.test.ts` (3, 6-7, 16), web `tests/gitHandshake.test.ts` (9-14, F2-F4), web `tests/gitHandshakeView.test.ts` (15).
