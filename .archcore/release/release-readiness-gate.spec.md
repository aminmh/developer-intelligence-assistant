---
title: "Release Readiness Gate for One Project and Environment"
status: draft
tags:
  - "api"
  - "code-quality"
---

## Purpose & Scope

Normative for the release readiness gate: given a candidate commit of one project and a target environment, return one outcome a CI job can enforce, with the findings and checks behind it. The decision and its reasons: @.archcore/release/release-gate-blocks-only-on-confirmed-findings.adr.md.

Dependents: CI jobs and coding agents through `/api/ide` with IDE tokens; operators in the web UI who record baselines and accept findings.

Covered: baseline resolution, the gate's outcome rules, finding effects, acceptances, check statuses, the HTTP and IDE surface.

Not covered: the regression check's own evidence (@.archcore/regression/regression-check.spec.md), the impact walk, multi-project release manifests, post-deployment monitoring, and running tests or deployments.

## Surface

- Package @api/Python-Service/app/release/ [assumption: new]: `baseline.py`, `gate.py`, `store.py`, `http.py`. Finding rules and check statuses: @api/Python-Service/app/regression/findings.py.
- Python routes [assumption]: `GET /projects/{p}/release-gate` (query `candidate`, `environment`, optional `baseline`), `PUT /projects/{p}/release-baselines/{environment}`, `POST /projects/{p}/release-gate/acceptances`.
- Web: `GET /api/ide/projects/:projectId/release-gate` in @web/src/server/ideRoutes.ts; session routes for baselines and acceptances in @web/src/server/releaseGateRoutes.ts [assumption: new].
- Evidence read: regression check reports (@api/Python-Service/app/regression/model.py `new_report`; `rule_changes` in @api/Python-Service/app/regression/static_rules_diff.py), Sentry fields on impacted symbols (@.archcore/runtime-telemetry/sentry-runtime-evidence.spec.md clause 31).
- Baselines read: `SnapshotRegistry.running_deployments` and `get` (@api/Python-Service/app/telemetry/registry.py).
- Gate fields: `outcome` (`pass`, `conditional`, `block`, `incomplete`), `reason`, `project_id`, `environment`, `baseline` (`commit_sha`, `revision_id`, `source`: `request`, `recorded`, `deployment`), `candidate` (`commit_sha`, `revision_id`), `check_id`, `policy_version`, `findings[]`, `checks[]`, `acceptances[]`, `suggestions[]` and `drafted_rules[]` (gap handling).
- Finding fields: `finding_id`, `category`, `severity` (`blocker`, `high`, `medium`, `low`), `confidence` (`confirmed`, `probable`, `unknown`), `effect` (`blocks`, `needs_acceptance`, `advisory`), `origin` (`confirmed_source`, `inferred`; @.archcore/release/release-gate-gap-handling.spec.md), `summary`, `evidence[]`, `acceptance`.
- Check fields: `name` (`impact`, `contracts`, `static_rules`, `boundaries`, `replay`, `runtime`, `frontend`, `tests`), `status` (`passed`, `failed`, `skipped`, `unavailable`), `reason`. `boundaries` is `skipped` for a report made before the module dependency diff existed.

## Normative Behavior

1. WHEN a gate is requested, the gate service MUST resolve one authorized project and the candidate commit's ready revision.
2. WHEN the request names a baseline commit, the gate service MUST use it with source `request`.
3. WHEN no baseline is named and one is recorded for the environment, the gate service MUST use it with source `recorded`.
4. WHEN no baseline is named or recorded, the gate service MUST use the one commit running in that environment, with source `deployment`.
5. WHEN a finished regression check exists for the baseline and candidate revisions, the gate service MUST compute the outcome from its report.
6. WHEN no such check exists and the caller may start one, the gate service MUST start a static check and return `incomplete` with its id. [assumption]
7. WHEN the report lists a `breaking` contract change, the gate service MUST add a `confirmed` `blocker` finding with effect `blocks`.
8. WHEN the static rule diff introduces a finding of blocking severity, the gate service MUST add a `confirmed` finding with effect `blocks`.
9. WHEN a replayed route has verdict `suspected_regression`, the gate service MUST add a `confirmed` `high` finding with effect `needs_acceptance`.
10. WHEN the report lists a `risky` contract change, the gate service MUST add a `probable` finding with effect `needs_acceptance`.
11. WHEN a finding comes from a model judgment or from Sentry history, the gate service MUST give it effect `advisory`.
12. WHEN an impacted route or symbol is `not_covered`, the gate service MUST add an `unknown` finding with effect `advisory`.
13. WHEN any finding has effect `blocks`, the gate service MUST return outcome `block`.
14. WHEN nothing blocks and a `needs_acceptance` finding has no valid acceptance, the gate service MUST return outcome `conditional`.
15. WHEN nothing blocks and every `needs_acceptance` finding is accepted, the gate service MUST return `pass` with the acceptances listed.
16. WHEN an operator or admin accepts a finding in a browser session, the gate service MUST store user, reason, finding, check and expiry.
17. WHEN an IDE request reaches the gate route, the web server MUST authenticate the IDE token and re-check project read access.
18. WHEN the gate answers, the gate service MUST list every check with its status and the reason for each non-passed status.
19. WHEN the same baseline, candidate and policy version are asked again, the gate service MUST return the same outcome and finding ids.
20. WHEN an operator records a baseline for an environment, the gate service MUST store the commit, the user and the time.
21. WHEN the CI step runs without a project, the CI step MUST infer the project from the repository URL through project matching.
22. WHEN the CI step runs without an environment, the CI step MUST use the CI deployment environment, else `production`.
23. WHEN a CI token records a baseline after a deploy, the gate service MUST store the commit, the token and its creator.
24. WHEN a commit is indexed and an environment has a baseline, the gate service MUST start a static check against that baseline. [assumption] For a project with a Git source this also covers environments running exactly one commit, and every gate answer carries `links` (@.archcore/release/release-gate-automation.spec.md).
25. WHEN a finding's category and evidence key were accepted against the same baseline commit, the gate service MUST apply that acceptance until it expires.
26. WHEN the CI step finishes, the CI step MUST publish the outcome as a commit status linking to the release gate panel.
27. WHEN a user without operator access opens the release gate panel, the web UI MUST hide the forms that accept findings or record baselines.

## Constraints & Invariants

- The gate MUST NOT build, run or deploy project code; the CI job enforces the outcome.
- `incomplete` is never a pass.
- Only contract diff classification, the Semgrep rule diff and boundary rules of severity `error` (@.archcore/regression/dependency-and-boundary-diff.spec.md) produce effect `blocks`; all three are deterministic. Evidence inferred from code when a project has no contract file or rule pack never blocks.
- `policy_version` is `5`: version 2 added boundary rule findings, version 3 added finding origin and inferred evidence, version 4 front-end release findings (@.archcore/frontend-assist/frontend-release-checks.spec.md), version 5 weakened-test findings (@.archcore/agent-test-checks/agent-written-test-checks.spec.md); a gate read under an earlier version is not comparable.
- Model judgments and Sentry history never change the outcome.
- A finding id is a hash of category, check id and evidence key, so it is stable across repeated reads.
- An acceptance binds one finding's category and evidence key to one baseline commit; a new baseline needs new acceptances.
- Acceptances expire after 14 days by default. [assumption]
- Teammate tokens read gates only; they never start checks or record anything.
- Project CI tokens read gates, start checks and record baselines; they never accept (@.archcore/release/projects-have-ci-tokens-that-never-accept.adr.md).
- One gate covers one project and one environment.

## Failure Behavior

1. IF the candidate commit has no ready revision, THEN the gate service MUST return `incomplete` with reason `candidate_not_indexed`.
2. IF no baseline resolves, THEN the gate service MUST return `incomplete` with reason `baseline_unknown`.
3. IF the environment runs more than one commit and no baseline is named or recorded, THEN the gate service MUST return `incomplete` with reason `baseline_ambiguous`.
4. IF the check failed or reports impact coverage unavailable, THEN the gate service MUST return `incomplete`.
5. IF the check reports partial coverage, THEN the gate service MUST mark the affected checks `unavailable` and compute the outcome from the rest.
6. IF an acceptance comes from an IDE token or a user without operator access, THEN the web server MUST refuse it with 403.
7. IF an acceptance has expired, THEN the gate service MUST treat its finding as not accepted.
8. IF Sentry evidence cannot be read, THEN the gate service MUST mark the `runtime` check `unavailable` and keep the outcome.
8a. IF the module `check-ins` did not run at the time of the check, THEN the reason of the `runtime` check MUST name that module instead of a failed read.
9. IF a CI token requests a route outside its three allowed actions, THEN the web server MUST refuse it with 403.
10. IF the repository URL matches no project or several, THEN the CI step MUST fail and name the matching projects.
- While the module `release-gate` is off, the CI step reports `incomplete` with the reason `module_disabled`: @.archcore/modules/optional-modules.spec.md clauses 5 and 28.

## Conformance

An implementation conforms when every outcome follows from stored evidence, missing evidence never yields `pass`, and no token-authenticated request can record an acceptance.

Given a check whose report holds one `breaking` contract change and an accepted replay difference, When the gate is read, Then the outcome is `block` and the blocker cites the contract item.

Check map (`docker compose run --rm --no-deps python-api python -m pytest tests/<file> -k <name>`; web: `npm test` in @web/):

- 1, F1: test_release_gate.py::test_candidate_must_be_indexed
- 2–4, 20, F2–F3: test_release_baseline.py::test_baseline_precedence_and_ambiguity
- 5–6: test_release_gate.py::test_reuses_or_starts_static_check
- 7–12: test_release_gate.py::test_finding_effects_by_source
- 13–15, F7: test_release_gate.py::test_outcome_rules_and_expiry
- 16: test_release_store.py::test_acceptance_recorded_with_expiry
- 17, F6: web/tests/releaseGateRoutes.test.ts "ide token reads gate but cannot accept"
- 18, F4–F5, F8: test_release_gate.py::test_check_statuses_and_incomplete
- F8a: test_modules_registry.py::test_uses_of_a_disabled_module_is_reported_off_in_a_release_check
- 19: test_release_gate.py::test_repeat_read_is_stable
- 21–22, F10: `python3 -m unittest ide/ci/release-gate/test_release_gate_step.py`
- 27: web/tests/modulesNav.test.ts "only operators are offered gate actions"

## Clarifications

- 2026-12-05: review of PR #48 (`feature/agent-verification`). The code adds a `boundaries` check and lets boundary rules of severity `error` block, with `POLICY_VERSION = "2"` in @api/Python-Service/app/regression/findings.py. The user confirmed that the spec follows the code. Agent verification reuses these finding rules (`findings_from_report`, `checks_for`).

- 2026-11-30: the user asked to re-scope @prompts/dia-release-intelligence-plan.md to one project between two commits, built on the regression check, change impact, contract changes, introduced static findings and Sentry evidence, with a CI-readable gate and agent read access through IDE tokens.
- 2026-11-30: whether a gate read may start a missing static check (clause 6) was not asked; recorded as `[assumption]`. The alternative is that CI starts the regression check first and the gate only reads.
- 2026-11-30: the user asked to cut developer input to one CI line and one secret. Clauses 21–26, F9–F10, the CI token constraint and the acceptance carry-forward were added for Phase 4 of @.archcore/release/implement-release-readiness-gate.plan.md. Clause 25 replaces "an acceptance binds one check". Clause 24 (checks start on indexing) is `[assumption]`: it spends a check per indexed commit and environment.
