---
title: "AI-Derived Gate Evidence Needs Acceptance and Never Blocks"
status: draft
tags:
  - "api"
  - "code-quality"
---

## Context

The release gate reads a regression check and blocks only on deterministic evidence from sources a person defined: a breaking diff between two contract versions, a Semgrep finding of blocking severity introduced by the candidate, and a broken boundary rule of severity `error` (@.archcore/release/release-gate-blocks-only-on-confirmed-findings.adr.md, @.archcore/release/release-readiness-gate.spec.md).

Projects often define none of these. With no contract file, no enabled rule pack and no boundary rules, the contract diff, rule diff and boundary diff have nothing to compare, so the gate has little to say. The chat agent already searches code with Semgrep tools (@api/Python-Service/app/agent_tools/static_rules.py), and the app can draft and self-test a rule from plain language (@api/Python-Service/app/code_quality/rule_generation.py). Route analysis already lists a revision's routes and handlers (@.archcore/regression/regression-check.spec.md).

## Decision

- When a project has no contract, no enabled rule pack or no boundary rules, the gate fills the gap. Route analysis yields a route-level contract per revision (no model needed), and the AI drafts Semgrep rules for the diff. Deterministic tools then confirm the result: the contract classifier diffs the inferred contracts, and Semgrep runs the drafted rules on both revisions.
- Evidence that comes from an inferred contract or a drafted rule is labelled origin `inferred`, with `inferred_by` naming the method (`route_analysis` or `model`). (First drafted as `ai_derived`; renamed on 2026-12-06 because route-level inference uses no model.) Its findings take effect `needs_acceptance` at most. They never take effect `blocks`, whatever the rule's severity or the contract change's class.
- Evidence from a contract file, a rule pack or a boundary rule that a person saved keeps its current effects. A person can promote an inferred contract or a drafted rule by saving it.
- A step the investigator cannot finish produces an `advisory` gap finding that names the missing input and how to supply it. A gap never turns into `pass`.
- Boundary rules the AI proposes are suggestions only. They affect no outcome until a person saves them.

Decided by the user on 2026-12-06 (option 1: "AI-derived findings need acceptance").

## Alternatives Considered

- **AI-derived findings can block.** Rejected: a wrong drafted rule or a wrong inferred contract would stop a release, and teams would learn to bypass the gate.
- **AI-derived findings are advisory only.** Rejected: with no contract and no rules defined, the gate would show notes and never change an outcome, so it adds nothing for those projects.
- **Leave gaps as `incomplete`.** Rejected: the user wants the gate usable in any case.

## Consequences

- A project with no contract and no rules gets real findings and outcome `conditional`. It never gets `block` from AI evidence alone.
- Every acceptance of an AI-derived finding names a rule or contract a person can inspect, because the investigator stores its drafts with the check.
- The investigator sends source excerpts to a model, so it respects the project's remote model consent (@.archcore/agent-tools/remote-model-source-access-requires-project-consent.adr.md). Without consent the gate records a gap and goes on.
- [expected] Operators accept more findings on projects with no hand-written rules. Promoting good drafts into saved rules lowers that over time.
- `policy_version` becomes `3`; a gate read under version `2` is not comparable.

## Superseded when

- Pilot data shows operators accept more than 9 in 10 AI-derived findings without change (not measured yet), which would make `needs_acceptance` noise.
- A deterministic source covers the gap, such as a contract generated from framework metadata.
