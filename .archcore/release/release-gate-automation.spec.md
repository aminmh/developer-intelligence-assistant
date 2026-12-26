---
title: "Release Gate Automation: Statuses, Baselines and Accept Links Without a CI File"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Purpose & Scope

Extends @.archcore/release/release-readiness-gate.spec.md so the gate needs no CI file. DIA starts checks when a commit is indexed, records the baseline after a deploy, posts the outcome as a commit status, and links that status to the finding an operator must accept. Credential decision: @.archcore/release/dia-posts-gate-statuses-with-the-git-source-token.adr.md.

Covered: checks on indexing for telemetry-seen environments, automatic baselines from the deployment monitor and deployment webhooks, the status queue and publisher, gate links and deep-linked findings.

Not covered: organization-level tokens (declined), GitHub Apps, accepting findings from outside a browser session.

## Surface

- Python: @api/Python-Service/app/release/auto.py, @api/Python-Service/app/release/store.py (table `release_status_posts`), @api/Python-Service/app/release/http.py.
- Triggers: @api/Python-Service/app/release/module.py registers `start_checks_quietly` and `record_deployed_quietly` in @api/Python-Service/app/index/revision_hooks.py, after the API contracts hook; indexing and the deployment report announce there and import no release code.
- Python routes (internal secret only): `GET /release/status-queue`, `POST /release/status-queue/ack`, and `POST /release/deploy-events` (body `repository`, `environment`, `commit_sha`; GitHub sends `owner/name`, GitLab the project URL, both resolved to the stored repository key). Webhook deploys are recorded by `deployment-event`; monitor deploys by `deployment-monitor`.
- Web: `RELEASE_STATUS_INTERVAL_MS` (default 60000, 0 disables) paces the publisher. [assumption] Any Git host other than github.com is posted to as GitLab.
- Web: @web/src/server/releaseStatusPublisher.ts, deployment events in @web/src/server/gitWebhookRoutes.ts (GitLab `Deployment Hook`) and @web/src/server/codeQualityRoutes.ts (GitHub `deployment_status`), deep link in @web/src/components/release/ReleaseGate.vue.
- Gate fields added: `links.panel`; per finding `link` when its effect is `needs_acceptance`. Links are paths; the web server and the CI step prefix the app origin.
- Link query: `?tab=code-quality&panel=release-gate&project=<p>&gate_candidate=<sha>&gate_env=<env>[&finding=<id>]`.
- Status mapping (as the CI step): pass → success; conditional → pending; block → failure; incomplete → pending.

## Normative Behavior

1. WHEN a commit is indexed, the gate service MUST start checks for environments with a recorded baseline.
2. WHEN a commit is indexed and the project has a Git source, the gate service MUST also start checks for environments running exactly one commit.
3. WHEN checks start for a candidate and the project has a Git source, the gate service MUST queue a status per environment.
4. WHEN the deployment monitor reports one running commit that differs from an environment's recorded baseline, the gate service MUST record it.
5. WHEN a verified GitHub `deployment_status` event reports `success`, the web server MUST record its commit as that environment's baseline.
6. WHEN a verified GitLab deployment event reports `success`, the web server MUST record its commit as that environment's baseline.
7. WHEN the status queue is read, the gate service MUST return each pending status with its current gate outcome and link.
8. WHEN a queued outcome differs from the last posted one, the status publisher MUST post it to the commit.
9. WHEN the status publisher posts, the status publisher MUST use the Git source token and context `release-gate/<environment>`.
10. IF the token is missing, unauthorized or unreachable, THEN the status publisher MUST keep the status queued with the reason.
11. WHEN the gate answers, the gate service MUST include a link to the gate panel for that project, candidate and environment.
12. WHEN a finding needs acceptance, the gate service MUST include a link that opens that finding.
13. WHEN the panel opens with a finding in its URL, the web view MUST read that gate and open that finding's accept form.
14. WHEN a status was posted with outcome `pass` or `block`, the gate service MUST stop queuing that status.

## Constraints & Invariants

- Only operators in a browser session accept findings; links never accept.
- A webhook without a valid signature or secret records nothing.
- A queued status expires 7 days after its commit was indexed. [assumption]
- The CI step and DIA post the same context; neither depends on the other.

## Failure Behavior

1. IF the deployment monitor sees several commits in one environment, THEN the gate service MUST leave its recorded baseline unchanged.
2. IF a deployment event names an unknown commit or project, THEN the web server MUST ignore it with 202.
3. IF posting fails with 401, 403 or 404, THEN the status publisher MUST record `token_lacks_access` and retry on the next round.

## Conformance

Given a project with a Git source and a running production deploy, When a new commit is indexed, Then a check starts, a pending status is posted, and when the check finishes the status turns success or failure with a link to the gate.

Check map: `test_release_automation.py` (1-4, 7, 11-12, 14, F1), web `tests/releaseStatusPublisher.test.ts` (8-10, F3), web `tests/gitWebhookRoutes.test.ts` and `tests/codeQualityGitSource.test.ts` (5-6, F2), web `tests/releaseGate.test.ts` (13).
