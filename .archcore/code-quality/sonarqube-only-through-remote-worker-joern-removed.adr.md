---
title: "SonarQube Only Through a Remote Worker; Joern and the Local Analyzer Stack Removed"
status: accepted
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Context

The analyzer design (@.archcore/code-quality/external-static-analyzer-integrations.spec.md, @.archcore/code-quality/remote-analyzer-worker.spec.md) offered two SonarQube set-ups: a per-project remote worker with remote SonarQube ("Developer Mode", gated by a global administrator toggle), and a local worker with a local SonarQube and PostgreSQL in the Docker stack ("Production Mode"). It also offered Joern as a second analyzer. On 2026-11-28 the user decided to narrow this.

## Decision

- Joern is removed everywhere: the runner, worker analyzer, settings, capabilities, assessment evidence, UI card and the worker image layer.
- SonarQube is supported only through the per-project remote analyzer worker: HTTPS address, pinned certificate, source-transfer consent, separate SonarQube consent, and the token in the OS credential store.
- The local SonarQube, PostgreSQL and analyzer-worker services, the `analyzer` Compose profile, the optional `sonarqube` installer choice and Production Mode's deployment-owned worker target are removed.
- The global Developer Mode toggle for analyzers is removed; a project's remote worker is gated only by that project's own enable and consent settings. The application's `APP_DEPLOYMENT_MODE` remains for other features such as performance targets.
- Installer choices saved with the removed `sonarqube` option keep validating; the option is ignored.

Decided by the user on 2026-11-28.

## Alternatives

- **Keep the local worker and local SonarQube, remove the remote path.** Rejected by the user.
- **Keep the global Developer Mode toggle.** Rejected: with one supported set-up it only adds a switch that can suspend every project.

## Consequences

- Spec clauses on Joern (integrations spec 14–16), Production Mode (worker spec 17–18) and the global Developer Mode preference (worker spec 21–22) are withdrawn.
- Psalm taint analysis and secrets scanning still fall back to the API when no worker is configured.
- A stored `joern` key in saved project settings is ignored and dropped on the next save.
- The remote worker image tag no longer contains the Joern version.
