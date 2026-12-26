---
title: "Connecting a GitLab Repository Through the Git Source Handshake"
status: draft
tags:
  - "actor:user"
  - "component:code-quality"
---

## Subject

Developer Assistant's Git source tab, illustrating @.archcore/code-quality/git-source-handshake.spec.md clauses 3, 5, 8-15 and failure clauses 2 and 4. Operators read it to see the connection flow; reviewers use it to check the handshake against the running app.

## Actors

| Actor | Who they are | What they want |
|---|---|---|
| Operator | A project operator setting up a repository | Pushes and deployments reach the app without editing server files |
| GitLab | The provider hosting the repository | Deliver push, merge request and deployment events to a verified address |

## Flows

### Operator

Anchors: @web/src/components/code-quality/GitSourceSetup.vue, @web/src/server/gitHandshake.ts, @web/src/server/codeQualityRoutes.ts

1. Operator saves the repository URL, branch and token; the tab shows the source with "Token saved".
2. Operator generates a webhook secret; the tab shows the secret once with a copy button.
3. Operator starts the handshake; the tab lists four steps, each with its state.
4. Operator sees `repository` and `status_scope` passed for a token with the `api` scope.
5. Operator asks the app to register the webhook; the tab shows `webhook` passed.
6. Operator waits for the test delivery; the tab shows `delivery` passed with its time.

Extensions:

- 4a. Operator sees `status_scope` failed for a read-only token; the fix names the `api` scope.
- 5a. Operator sees the token lacks webhook rights; the tab shows the address, events and secret steps.
- 6a. Operator sees `delivery` failed after 30 seconds; the reason names the unreachable address.

### GitLab

Anchors: @web/src/server/gitWebhookRoutes.ts, @web/tests/gitWebhookRoutes.test.ts

1. GitLab sends the test push event with the secret; the app records the delivery time.
2. GitLab sends a later push with the secret; the app fetches the branch head.

Extensions:

- 1a. GitLab sends an event for an unknown repository; the app answers 401.

## Examples

Background:
Given the project had a GitLab Git source on `main` with a saved token.
And the webhook address was `https://dia.example.com`.

### Generating a secret

Illustrates: 3

Given no webhook secret existed for the source.
When the operator generated a secret.
Then the tab showed the secret once.
And a later reload showed only "Secret set" and its date.

### Registering with a Maintainer token

Illustrates: 11, 12, 14

Given the token had the `api` scope and Maintainer access.
When the operator registered the webhook.
Then GitLab held one hook for `https://dia.example.com/api/git/gitlab/webhook` with push, merge request and deployment events.
And the test delivery arrived and `delivery` passed.

### Starting the handshake without the helper

Illustrates: F2

Given the desktop helper was not running.
When the operator started the handshake.
Then `repository` failed with the reason that the helper is not running.
And the other steps showed `skipped`.

## Open Questions

- Should the tab remind operators to regenerate a secret after some age?
- Should a failed delivery retry once on its own before reporting?
