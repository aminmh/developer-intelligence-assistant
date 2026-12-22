---
title: "Live Checks Pause for the Developer to Authenticate"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
  - "security"
---

## Context

The live part sent the target's saved login on its own as a form-encoded POST. On a developer's app that login answered 500, and nothing let the developer correct it during the run.

## Decision

The assessment run pauses before its first authenticated step and asks the starting user for a Bearer token or a login, tried against the target until accepted, declined or ten minutes pass. A saved Bearer token the app accepts is used without asking. Code: `api/Python-Service/app/code_quality/live_auth.py`.

## Alternatives

- Ask before the run starts: rejected, because a public target only shows it needs authentication once probed.
- Keep automatic HTTP login and report `login_failed`: rejected, because the developer cannot fix the request without restarting.

## Consequences

- A run with live checks can wait for a person, so an unattended HTTP-login run takes up to ten minutes longer and then continues unauthenticated.
- The waiting state is held in the API process, so it needs a single API worker and is lost on restart.
- Tokens and passwords stay in memory and appear in no report or log.