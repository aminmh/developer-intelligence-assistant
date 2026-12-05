---
title: "The App Assesses, CI Enforces; the Release Gate Blocks Only on Confirmed Findings"
status: draft
tags:
  - "api"
  - "code-quality"
---

## Context

A pipeline needs one answer before it deploys a commit: may this candidate replace what runs now. The regression check already compares two revisions of one project and lists breaking contract changes, Semgrep findings introduced by the candidate (@api/Python-Service/app/regression/static_rules_diff.py, `BLOCKING_SEVERITIES`), replay differences and model-judged equivalence (@api/Python-Service/app/regression/model.py). Much of that evidence is probabilistic: equivalence verdicts are labelled "model judgment, not proof", and AI contract drift never exceeds `risky` (@api/Python-Service/app/api_contracts/ai_drift.py). A gate that blocked on such evidence would stop releases on guesses, and teams would learn to bypass it [assumption].

## Decision

Adopted a release gate in the Python service (@api/Python-Service/app/release/ [assumption: new]) that computes `pass`, `conditional`, `block` or `incomplete` from a regression check between the environment's deployed commit and the candidate, blocks only on deterministic evidence (breaking contract diffs, introduced Semgrep findings of blocking severity, and, since 2026-12-05, new module dependencies that break a boundary rule of severity `error`), and leaves enforcement to the caller's CI job.

## Alternatives Considered

1. The full multi-repository Release Intelligence platform from @prompts/dia-release-intelligence-plan.md — deferred because it needs organizations, multi-repository projects and cross-repository graph edges, which the organization platform plan postponed on 2026-11-27.
2. Blocking on every finding at `high` severity, including model judgments and Sentry history — rejected because model verdicts are labelled as not proof and a false block costs a release.
3. The app running the deployment or the tests itself — ruled out because the app never builds or executes project code (@.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md).
4. An advisory report with no outcome field — rejected because a pipeline then needs its own parser of every finding kind to decide.

## Consequences

- A CI job decides from one field; any outcome but `pass` stops it unless its own policy says otherwise.
- Missing evidence (no deployed baseline, candidate not indexed, impact coverage unavailable) yields `incomplete`, never `pass`.
- Replay differences and `risky` contract changes need an operator's recorded acceptance before the gate passes; model judgments and Sentry history stay advisory.
- The gate covers one project and one environment; a release spanning several projects needs one gate call per project until the organization platform exists.
- [expected] False blocks stay rare because only three deterministic sources can block. The third, boundary rules, is written by the project's own operators (@.archcore/regression/dependency-and-boundary-diff.spec.md).
- [expected] Some real regressions pass the gate when they show only in model judgment or runtime history.

## Superseded when

- The organization platform reaches its Phase 3 (cross-repository edges), so one gate can cover a multi-project release.
- Pilot data shows more than 1 in 10 `block` outcomes were overridden as false (the current rate is not measured).
- A deterministic test-result source (CI test results tied to the candidate commit) becomes available as evidence.
