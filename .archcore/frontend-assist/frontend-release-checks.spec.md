---
title: "Front-End Release Checks: Deprecated APIs and Release Facts in the Gate"
status: draft
tags:
  - "code-quality"
  - "component:release-gate"
  - "frontend"
---

## Purpose & Scope

Normative for two upgrade and release reads of a front end: deprecated framework and library API use in its source, and the front-end facts that change between a deployed commit and a release candidate (bundle growth, environment variables, routes and guards, vulnerable packages), as the regression check reports them and the release gate turns them into findings. Dependents: the front-end checks, the regression check report, the release gate and its panel, CI jobs reading the gate, and coding agents through MCP.

Not covered: making front-end facts block a release. The gate blocks only on the deterministic evidence its decision names; front-end findings need acceptance or are advisory.

## Surface

- Deprecated API findings: rule ids `deprecated/<api>` in `maintainability` with severity `WARNING`, from @api/Python-Service/app/projects/ui_source/frontend_checks.py.
- UI map additions in @api/Python-Service/app/projects/ui_source/ui_map.py: `env_vars` (names read through `process.env` or `import.meta.env`), and per route `guards` (the names its hooks reference).
- Release facts: `frontend_release_facts(...)` in @api/Python-Service/app/regression/frontend_release.py, stored in the regression report under `frontend` by @api/Python-Service/app/regression/service.py.
- Gate category `frontend` and check row `frontend` in @api/Python-Service/app/regression/findings.py; shown by @web/src/components/release/ReleaseGate.vue and `get_release_gate` in @ide/mcp/dia_mcp.py.
- Effects: `needs_acceptance` for a new `high` or `critical` vulnerable package, bundle growth of 10% or 100 kB and more, a new environment variable, a removed route, and a changed route guard; `advisory` for everything else.

## Normative Behavior

1. WHEN front-end source uses an API on the deprecated list, the checks MUST report a `deprecated/<api>` finding naming the replacement.
2. WHEN the UI map is built, the extractor MUST record each environment variable name read through `process.env` or `import.meta.env`.
3. WHEN the UI map is built, the extractor MUST record per route the names its guards and resolvers reference.
4. WHEN release facts are computed for two commits, the service MUST report bundle growth from their uploaded bundle reports.
5. WHEN release facts are computed, the service MUST report environment variables added and removed between the two UI maps.
6. WHEN release facts are computed, the service MUST report routes added and removed, and routes whose guards changed.
7. WHEN release facts are computed, the service MUST report vulnerable packages in the candidate's audit report that the base's lacks.
8. WHEN release facts are computed, the service MUST report deprecated API findings the candidate has and the base lacks.
9. WHEN a regression check finishes, the service MUST store the release facts in its report under `frontend`.
10. WHEN the gate reads a report with `frontend` facts, it MUST turn each fact into a finding with the effect the Surface table assigns.
11. WHEN the gate answers, it MUST include a `frontend` check row: `passed`, `failed`, `skipped`, or `unavailable` naming missing reports.
12. WHEN the gate panel or `get_release_gate` shows findings, it MUST show front-end findings with their category and effect.

## Constraints & Invariants

- A front-end finding MUST NOT have the effect `blocks`.
- A fact that needs a report the commit lacks MUST read as not measured, never as no change.
- A finding's key MUST be stable across checks of the same base, so an acceptance carries.
- Environment variables read only in a top-level tooling folder (`tools/`, `scripts/`, `bin/`, `ci/`, `.github/`, `.gitlab/` and similar) MUST NOT be recorded: the pipeline sets them, not the deployed environment.
- A deprecation MUST NOT be reported when the project's declared version of that framework or library predates it.

## Failure Behavior

1. IF either commit lacks a bundle or audit report, THEN the facts MUST name it under `not_measured`.
2. IF a UI map of either commit cannot be built, THEN the service MUST store `frontend` with `available: false` and the reason.
3. IF facts list `not_measured` and no front-end finding needs acceptance, THEN the gate MUST read the `frontend` row `unavailable`.

## Conformance

An implementation conforms when it satisfies every MUST clause, invariant and failure rule above.

Given a candidate whose audit adds `lodash` with severity `high` and whose bundle grows 140 kB,
When the gate is read,
Then it holds two `frontend` findings that need acceptance, and its outcome is `conditional`, not `block`.

Check map (pytest in the `python_api` container; MCP with `python3 -m unittest`):
- 1: `tests/test_frontend_checks.py` `deprecated_apis`
- 2-8: `tests/test_frontend_release.py` `release_facts`
- 9, F1-F2: `tests/test_frontend_release.py` `regression_report_has_frontend`
- 10-11, F3: `tests/test_release_gate.py` `frontend_findings`
- 12: `ide/mcp/test_dia_mcp.py` `FrontendGateTest`

## Clarifications

- 2026-12-09: front-end findings never block, so the existing blocking decision stands unchanged; making a new high or critical vulnerability block would amend that decision and is the user's call.