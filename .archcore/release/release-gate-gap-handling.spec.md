---
title: "Release Gate Gap Handling: Inferred Contracts, Drafted Rules and Gap Findings"
status: draft
tags:
  - "api"
  - "code-quality"
---

## Purpose & Scope

Extends @.archcore/release/release-readiness-gate.spec.md so the gate gives useful findings when a project has no contract file, no enabled rule pack or no boundary rules. The regression check infers or drafts the missing evidence; deterministic tools confirm it. Decision: @.archcore/release/ai-derived-gate-evidence-needs-acceptance-and-never-blocks.adr.md.

Covered: the triggers for inference and drafting, inferred contracts, drafted Semgrep rules, boundary suggestions, finding origin, gap findings, consent and storage.

Not covered: changing what a person-defined source can block, replay, Sentry evidence, organization-level rule policy.

## Surface

- Python: @api/Python-Service/app/regression/inferred_contract.py (route-level contract, called from `run_static` in @api/Python-Service/app/regression/service.py; report field `inferred_contract`: `state` `done`/`skipped`/`unavailable`, `inferred_by`, `reason`, `operations`, `changes`), findings in @api/Python-Service/app/regression/findings.py. Drafted rules: @api/Python-Service/app/regression/drafted_rules.py (report field `drafted_rules`: `state`, `gap`, `reason`, `rules[]`, `discarded[]`, `introduced[]`; one triage call names up to 3 risks, each drafted through `generate_rule`). Boundary suggestions: `suggest_rules` in @api/Python-Service/app/regression/structure_diff.py (report field `boundary_suggestions`; deterministic: a one-way base dependency A → B proposes `forbid B → A`, severity `warning`).
- Reused: @api/Python-Service/app/static_rules/rule_generation.py `generate_rule`, @api/Python-Service/app/agent_tools/static_rules.py (search and test), @api/Python-Service/app/projects/contract_breaks.py `classify`, @api/Python-Service/app/regression/static_rules_diff.py, @api/Python-Service/app/regression/structure_diff.py.
- Finding field added: `origin` (`confirmed_source`, `inferred`); inferred evidence names how it was derived (`inferred_by`: `route_analysis`, or `model` for drafted rules). Gate fields added: `suggestions[]` (proposed boundary rules), `drafted_rules[]` (`pack_id`, `title`, `request`, `yaml`, `tests`, `explanation`, `model`, `symbol`).
- Report field `contracts_off`: why no contract file was read, only while the `frontend` module is off. The contracts check is then never `passed` on contract files.
- Gap categories (finding `category`): `contract_missing`, `rules_missing`, `investigation_unavailable`. A project with no boundary rules gets `suggestions`, not a gap finding.
- `policy_version` is `3`.

## Normative Behavior

1. WHEN no provider contract has a valid version on both revisions, the regression service MUST infer route-level contracts from route analysis, labelled `inferred`.
2. WHEN both revisions have an inferred contract, the gate service MUST classify their difference with `breaking.classify`.
3. WHEN an inferred contract diff has a `breaking` or `risky` item, the gate service MUST add a finding with effect `needs_acceptance`.
4. WHEN a project has no enabled rule pack, the regression service MUST draft rules for the changed code and test each with `semgrep --test`.
5. WHEN a drafted rule passes its tests, the regression service MUST run it on both revisions and keep only matches new in the candidate.
6. WHEN a drafted rule matches new candidate code, the gate service MUST add a finding with effect `needs_acceptance`, whatever the rule's severity.
7. WHEN a project has no boundary rules, the structure differ MUST list proposed rules from the module structure under `suggestions`.
8. WHEN the structure differ proposes boundary rules, the gate service MUST NOT evaluate them until a person saves them.
9. WHEN inference or drafting cannot finish, the gate service MUST add an `advisory` gap finding naming the missing input and the fix.
10. WHEN the gate answers, the gate service MUST label every finding with `origin`.
11. WHEN a person saves a drafted rule as a project rule pack, the gate service MUST treat its later findings as `confirmed_source`.
12. WHEN a repeat read asks for the same baseline, candidate and policy version, the gate service MUST reuse the stored drafts.
13. WHEN the regression service stores a draft, the gate service MUST keep it with the check so an operator can read what was accepted.

## Constraints & Invariants

- A finding with origin `inferred` never has effect `blocks`.
- A model judgment never decides an outcome alone; a tool confirms every `inferred` finding.
- An inferred contract holds operations only (method and normalized path); renaming a path placeholder is no change.
- Inference and drafting never build, run or execute project code.
- Model-driven steps read source only for projects that consented to remote model access; route-level inference uses no model and needs no consent.
- Limits: at most 3 drafted rules per check, 3 repair attempts per rule, and at most 20 new matches per rule; a broader rule is discarded as too broad. [assumption]
- A gap is never hidden: it shows as an advisory finding, and the outcome stays as the base spec decides.

## Failure Behavior

1. IF the project has not consented to remote model source access, THEN the regression service MUST skip drafting and record `investigation_unavailable`.
2. IF the model is unreachable or over budget, THEN the regression service MUST stop drafting and record `investigation_unavailable`.
3. IF a drafted rule fails its tests after 3 attempts or matches too broadly, THEN the regression service MUST discard it with its reason.
4. IF no drafted rule remains or Semgrep cannot run, THEN the regression service MUST record `rules_missing` and keep the other evidence.
5. IF route analysis finds no routes or cannot read a revision, THEN the gate service MUST record `contract_missing` and mark the contracts check unavailable.

## Conformance

Given a project with no contract file, no enabled rule pack and a candidate that removes a route, When the gate is read, Then it returns `conditional` with an `inferred` finding that carries effect `needs_acceptance`, and no inferred finding carries effect `blocks`.

Check map (`docker compose run --rm --no-deps python-api python -m pytest tests/<file> -k <name>`): 1-2, F5 `test_inferred_contract.py`; 3, 9-10, F5 `test_release_gate.py -k origin`; 4-9, 12-13, F1-F4 `test_drafted_rules.py`; 11 web `tests/releaseGate.test.ts` (a saved draft becomes an enabled project rule pack, so later checks run it in the project's own rule diff). Clause 11 covers drafted rules only: an inferred contract has no document a person could save.
