---
title: "Dependency and Boundary Diff Between Two Revisions"
status: draft
tags:
  - "api"
  - "code-quality"
---

## Purpose & Scope

Normative for the architectural part of a regression check: which module-to-module dependencies and external packages a change adds or removes, and which boundary rules it breaks. It answers @docs/Agent-Independent Engineering Intelligence Platform.md Phase 8 ("detect new architectural violations", "detect unexpected dependency changes") and §3.4 examples such as "services cannot access another service's database directly".

Dependents: the regression report, agent verification (@.archcore/regression/agent-change-verification.spec.md), the improvement plan (@.archcore/check-in-calendar/check-in-improvement-plan.spec.md).

Covered: module keys, the module dependency diff, boundary rules and their findings, new external packages.

Not covered: building the symbol graph (@.archcore/agent-tools/change-impact-analysis.spec.md), cross-repository dependencies, organization-wide policy management.

## Surface

- Python [assumption: new]: @api/Python-Service/app/regression/structure_diff.py, @api/Python-Service/app/regression/boundaries.py.
- Capability `MODULE_BOUNDARIES` with `ModuleRecord(pattern, module, layer)`; Symfony and Laravel providers. [assumption: name]
- Project boundary rules: `rule_id`, `version`, `from` (module or layer pattern), `to`, `kind` (`forbid`, `allow_only`), `severity` (`error`, `warning`), `message`.
- Report fields: `module_edges` (`added[]`, `removed[]`, each `from`, `to`, `count`, `examples[]`), `boundary_findings[]`, `new_packages[]`.
- Rows section `dependencies` in the rows route (@.archcore/regression/regression-report-triage.spec.md).

## Normative Behavior

1. WHEN a check runs, the regression service MUST give each production symbol the module of its longest matching `MODULE_BOUNDARIES` record.
2. IF no record matches a symbol, THEN the regression service MUST use its top two path segments below its app's folder as the module. [assumption]
3. WHEN both revisions have graph edges, the structure differ MUST aggregate call, import and extends edges between modules per revision.
4. WHEN a module edge exists only in the candidate, the structure differ MUST list it in `module_edges.added` with up to 5 symbol examples.
5. WHEN a module edge exists only in the base, the structure differ MUST list it in `module_edges.removed`.
6. WHEN an added edge matches a `forbid` rule, the boundary evaluator MUST add a confirmed finding citing the rule, its version and examples.
7. WHEN an added edge leaves a module covered by an `allow_only` rule, the boundary evaluator MUST add a confirmed finding citing the rule.
8. WHEN a boundary finding's rule has severity `error`, the boundary evaluator MUST give it effect `blocks`.
9. WHEN a boundary finding's rule has severity `warning`, the boundary evaluator MUST give it effect `needs_acceptance`.
10. WHEN a violating edge already exists in the base, the boundary evaluator MUST mark it `existing` and give it effect `advisory`.
11. WHEN the candidate lockfile adds a runtime package absent from the base, the regression service MUST list it in `new_packages`.
12. WHEN a test, migration or generated symbol creates an edge, the structure differ MUST leave that edge out.
13. WHEN a boundary rule changes, the regression service MUST store the new version and keep earlier reports' versions.

## Constraints & Invariants

- Boundary findings are deterministic; no model decides them.
- Core modules never name a language or framework (@.archcore/regression/regression-evidence-comes-from-framework-capabilities.adr.md).
- Edges come only from the stored graph; nothing is parsed again at check time.

## Failure Behavior

1. IF graph edges are missing for either revision, THEN the report MUST list `module_dependencies` in `partial` and add no boundary finding.
2. IF the impact walk was truncated, THEN the structure differ MUST still diff full revision edges and say so in `notes`.
3. IF a boundary rule has an invalid pattern, THEN the rules API MUST refuse it with the pattern error.
4. IF the background search for references of either revision is unfinished, failed or stopped, THEN the structure differ MUST report `module_dependencies` as unavailable with that reason (@.archcore/knowledge-base/staged-indexing.spec.md clause 26).

## Conformance

Given rule `forbid Controller -> Repository` and a candidate controller that newly calls a repository, When the check runs, Then `boundary_findings` cites the rule, and an agent verification returns `block` for severity `error`.

Check map: `test_regression_structure_diff.py` (1–5, 12, F1–F2, F4), `test_regression_boundaries.py` (6–10, 13, F3), `test_regression_check.py -k new_packages` (11).
