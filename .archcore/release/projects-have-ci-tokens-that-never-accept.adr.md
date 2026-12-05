---
title: "A Project CI Token Reads Gates, Starts Checks and Records Baselines, but Never Accepts"
status: accepted
tags:
  - "api"
  - "auth"
---

## Context

The release gate (@.archcore/release/release-readiness-gate.spec.md) is read by CI through `/api/ide` with an IDE token. IDE tokens are personal or teammate tokens (@.archcore/frontend-assist/ide-tokens-are-personal-read-only-bearer-tokens.adr.md). Today a pipeline that should start missing regression checks must hold an operator's personal token, which ties the pipeline to one person and breaks when that person leaves or loses access. Recording the deployed commit is browser-only, so every deploy needs a person to record the baseline, or a runtime monitor that sees the environment.

The user asked to cut developer input to the minimum: one CI line and one secret.

## Decision

- A project administrator creates a **project CI token** in the browser, scoped to one project. It belongs to the project, not to a person, and names its creator for audit.
- A CI token may:
  - read the release gate;
  - start a missing static regression check, while its creator may operate the project;
  - record the commit running in an environment after a deploy;
  - match its repository URL to its project, so the CI step needs no project ID.
- A CI token may never accept a finding. Acceptances stay with operators in a browser session (@.archcore/release/release-gate-blocks-only-on-confirmed-findings.adr.md): a pipeline or an agent never approves its own release.
- A CI token reads nothing else: no contracts, events, code or reports outside the gate answer.
- It is checked by the web server like an IDE token, travels only through `/api/ide`, expires after 90 days [assumption], and is revocable by any administrator of the project. It stops working when its creator loses access to the project, like a teammate token.
- A recorded baseline names the token and its creator as the recorder.

## Alternatives

- **Keep personal operator tokens in CI.** No new token kind, but a pipeline depends on one person, and that person's token reads everything they can.
- **Let any IDE token record baselines.** Simpler, but a teammate token or a coding agent could then move the baseline and change what the gate compares.
- **Infer the baseline only from the runtime monitor.** No recording at all, but most projects have no runtime monitor in every environment.

## Consequences

- A team sets up the gate once: an administrator creates one CI token and stores it as a CI secret.
- Baselines follow deploys without anyone opening the app.
- The web server gains a third token kind; every `/api/ide` route must refuse a CI token unless it is one of the three allowed actions.
- The decision depends on the IDE token decision and extends it; that decision's draft status carries over.
