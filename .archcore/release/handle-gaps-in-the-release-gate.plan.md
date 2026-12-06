---
title: "Make the Release Gate Work With No Contract or Rules"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Goal

Implement @.archcore/release/release-gate-gap-handling.spec.md. A project with no contract file, no enabled rule pack and no boundary rules still gets useful findings from the gate. AI infers and drafts; deterministic tools confirm; AI-derived findings need acceptance and never block.

Baseline (2026-12-06): @api/Python-Service/app/release/gate.py computes the outcome from a finished regression check only. Missing evidence becomes `incomplete` or `partial`; nothing tries to fill the gap. `rule_generation.py` drafts and self-tests rules but saves nothing. `ai_drift.py` caps AI contract drift at `risky`.

## Tasks

### Phase 1: Contract gap

1. [x] T1 Infer a contract per revision from route analysis when no contract version exists

   - files: @api/Python-Service/app/regression/inferred_contract.py @api/Python-Service/app/regression/service.py @api/Python-Service/app/tests/test_inferred_contract.py
   - covers: release-gate-gap-handling#1-2, release-gate-gap-handling#F5
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_inferred_contract.py` passes
   - proof: `pytest tests/test_inferred_contract.py` @ 88e7f9c

2. [x] T2 Add finding origin, cap AI-derived effects at needs_acceptance and raise policy version to 3

   - files: @api/Python-Service/app/release/gate.py @api/Python-Service/app/tests/test_release_gate.py @api/Python-Service/app/tests/test_regression_boundaries.py
   - covers: release-gate-gap-handling#3, release-gate-gap-handling#9-10
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_gate.py -k origin` passes
   - proof: `pytest tests/test_release_gate.py -k origin` @ 88e7f9c

### Phase 2: Rule gap

3. [x] T3 Draft and self-test Semgrep rules for the diff when no rule pack is enabled

   - files: @api/Python-Service/app/regression/drafted_rules.py @api/Python-Service/app/regression/service.py @api/Python-Service/app/tests/test_drafted_rules.py
   - covers: release-gate-gap-handling#4, release-gate-gap-handling#F1-F4
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_drafted_rules.py` passes
   - note: also checked against real Semgrep (drafted ids `custom-drafted-<n>-<i>`, only new matches kept)
   - proof: `pytest tests/test_drafted_rules.py` @ 8994d8f

4. [x] T4 Run drafted rules on both revisions and turn candidate-only matches into findings

   - files: @api/Python-Service/app/regression/drafted_rules.py @api/Python-Service/app/release/gate.py @api/Python-Service/app/tests/test_drafted_rules.py
   - covers: release-gate-gap-handling#5-6, release-gate-gap-handling#9
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_drafted_rules.py` passes
   - proof: `pytest tests/test_drafted_rules.py` @ 8994d8f

5. [x] T5 Propose boundary rules from the module structure as unevaluated suggestions

   - files: @api/Python-Service/app/regression/structure_diff.py @api/Python-Service/app/regression/service.py @api/Python-Service/app/release/gate.py @api/Python-Service/app/release/http.py @api/Python-Service/app/tests/test_drafted_rules.py
   - covers: release-gate-gap-handling#7-8
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_drafted_rules.py -k boundary_suggestions` passes
   - proof: `pytest tests/test_drafted_rules.py -k boundary_suggestions` @ 8994d8f

### Phase 3: Gaps, storage and panel

6. [x] T6 Record gap findings, check model consent and keep drafts with the check

   - files: @api/Python-Service/app/regression/drafted_rules.py @api/Python-Service/app/tests/test_drafted_rules.py
   - covers: release-gate-gap-handling#9, release-gate-gap-handling#12-13, release-gate-gap-handling#F1-F2
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_drafted_rules.py -k "gaps or stored_drafts"` passes
   - note: drafts are stored in the regression report; the gate reuses the stored check for a baseline and candidate pair, so a repeat read never calls the model
   - proof: `pytest tests/test_drafted_rules.py -k "gaps or stored_drafts"` @ c3b550e

7. [x] T7 Show origin and gaps in the panel and let a person save a draft as a confirmed rule

   - files: @web/src/components/release/ReleaseGate.vue @web/src/utils/releaseGate.ts @web/tests/releaseGate.test.ts @api/Python-Service/app/release/gate.py @api/Python-Service/app/release/http.py
   - covers: release-gate-gap-handling#11
   - done when: `npx tsx --test tests/releaseGate.test.ts` passes
   - note: a drafted rule saves through the existing rule-pack route as an enabled project pack; a suggestion joins the project's boundary rules through the existing PUT. An inferred contract cannot be saved yet: that needs an OpenAPI document, which route analysis does not produce
   - note: `npm run lint` and `npx vite build` pass; not checked in a browser yet
   - proof: `npx tsx --test tests/releaseGate.test.ts` @ 9d9b317

8. [ ] T8 Run the gate on a real project with no contract and no rules

   - done when: a commit that removes a route gets `conditional` with an `ai_derived` finding, and no AI-derived finding blocks
   - proof: —

## Acceptance Criteria

- With no contract file, no enabled rule pack and no boundary rules, a removed route produces a `needs_acceptance` finding with origin `ai_derived`.
- No finding with origin `ai_derived` has effect `blocks`.
- A repeat read of the same baseline, candidate and policy version returns the same drafts and finding ids.
- Without remote model consent the gate records `investigation_unavailable` and returns the outcome the base spec gives.
- Python release and regression suites, web route tests, `npm run lint` and `npx vite build` show no new failures.

## Dependencies

- @.archcore/release/ai-derived-gate-evidence-needs-acceptance-and-never-blocks.adr.md
- @.archcore/release/release-readiness-gate.spec.md
- @.archcore/agent-tools/remote-model-source-access-requires-project-consent.adr.md: consent gate for the investigator.
- Hazard: model output varies between runs → drafts are stored with the check and reused (spec clause 12).
- Hazard: a drafted rule is noisy → its findings need acceptance and never block (ADR).

## Declared Delta

- create spec release-gate-gap-handling
- create adr ai-derived-gate-evidence-needs-acceptance-and-never-blocks
- change spec release-readiness-gate — findings gain `origin`, the gate answer gains `suggestions` and `investigation`, `policy_version` becomes 3
