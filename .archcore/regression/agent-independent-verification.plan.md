---
title: "Turn the Regression Check into Independent Verification for Coding Agents"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Goal

Let a coding agent (Codex, Claude Code) submit its change to DIA and get back an evidence-based verdict that DIA, not the agent, decides. This is §3.5, §10 (`validate_changes`) and Phase 8 of @docs/Agent-Independent Engineering Intelligence Platform.md, built on the existing regression check instead of a new engine. Contracts: @.archcore/regression/agent-change-verification.spec.md and @.archcore/regression/dependency-and-boundary-diff.spec.md.

Baseline (2026-12-04, `release.1.1.2` 1dd0064):
- **Already covered:** before/after comparison of two revisions; changed and impacted symbols (@api/Python-Service/app/regression/service.py); contract diffs; introduced and fixed Semgrep findings (@api/Python-Service/app/regression/static_rules_diff.py); package changes with upgrade notes; replay; characterization tests; code roles and a paged triage report (@.archcore/regression/regression-report-triage.spec.md); a release gate with deterministic finding effects (@api/Python-Service/app/release/gate.py `findings_from_report`).
- **Gaps:**
  - agents can only read the release gate through `/api/ide` (@web/src/server/ideRoutes.ts), and there is no MCP server
  - checks need two commits, and working trees are refused (@api/Python-Service/app/code_quality/index_readiness.py)
  - no intent or predicted-versus-actual comparison
  - no module dependency or boundary diff
  - tests are never run and their results can't be supplied
  - reports carry no rule, analyzer or knowledge versions
- **What the user chose (2026-12-04):** MCP over IDE tokens; working tree versus its base; ingest test results rather than run tests; all four improvement areas in scope.

## Tasks

### Phase 1: Verification core (backend)

1. [x] T1 Accept working-tree candidates and default their base to the recorded base commit

   - files: @api/Python-Service/app/regression/service.py @api/Python-Service/app/telemetry/registry.py @api/Python-Service/app/tests/test_regression_check.py
   - covers: agent-change-verification#1-2, agent-change-verification#F1-F2
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_check.py -k working_tree_candidate` passes
   - proof: `python -m pytest tests/test_regression_check.py -k working_tree_candidate` in the `api-python-api` image @ 3bf6dd1

2. [x] T2 Record base, candidate, rule-pack, analyzer, plugin, knowledge and policy versions in report provenance

   - files: @api/Python-Service/app/regression/provenance.py @api/Python-Service/app/regression/service.py @api/Python-Service/app/regression/static_rules_diff.py @api/Python-Service/app/tests/test_regression_check.py
   - covers: agent-change-verification#17-18
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_check.py -k provenance` passes
   - proof: `python -m pytest tests/test_regression_check.py -k provenance` in the `api-python-api` image @ 3bf6dd1

3. [x] T3 Add verifications that reuse or start a check and derive a verdict from gate findings

   - files: @api/Python-Service/app/regression/verification.py @api/Python-Service/app/regression/store.py @api/Python-Service/app/release/gate.py @api/Python-Service/app/tests/test_regression_verification.py
   - covers: agent-change-verification#3-8, agent-change-verification#19, agent-change-verification#F3, agent-change-verification#F5
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_verification.py -k verdict` passes
   - proof: `python -m pytest tests/test_regression_verification.py -k verdict` in the `api-python-api` image @ 3bf6dd1

4. [x] T4 Check declared intent: changes outside paths or symbols, and contract expectations

   - files: @api/Python-Service/app/regression/verification.py @api/Python-Service/app/tests/test_regression_verification.py
   - covers: agent-change-verification#9-11
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_verification.py -k intent` passes
   - proof: `python -m pytest tests/test_regression_verification.py -k intent` in the `api-python-api` image @ 3bf6dd1

5. [x] T5 Serve create and read verification routes in the Python API

   - files: @api/Python-Service/app/regression/http.py @api/Python-Service/app/tests/test_regression_verification.py
   - covers: agent-change-verification#1, agent-change-verification#4
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_verification.py -k routes` passes
   - proof: `python -m pytest tests/test_regression_verification.py -k routes` in the `api-python-api` image @ 3bf6dd1

### Phase 2: Agent access (IDE routes and MCP server)

Expanded and done 2026-12-04, at the user's request to implement all phases in one run.

6. [x] T6 Add IDE verification routes and accept `working_tree` or a commit SHA as candidate

   - files: @web/src/server/ideRoutes.ts @web/tests/ideRoutes.test.ts @api/Python-Service/app/regression/verification.py
   - covers: agent-change-verification#21
   - done when: web `npx tsx --test tests/ideRoutes.test.ts` passes
   - proof: `npx tsx --test tests/ideRoutes.test.ts` @ ef470b8

7. [x] T7 Add the stdio MCP server with `validate_changes` and `get_verification`

   - files: @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py @ide/mcp/README.md
   - covers: agent-change-verification#20
   - done when: `python3 -m unittest ide/mcp/test_dia_mcp.py` passes
   - proof: `python3 -m unittest ide/mcp/test_dia_mcp.py` @ ef470b8

### Phase 3: Predicted impact and test results

8. [x] T8 Store impact predictions and list predicted dependents nobody changed or tested

   - files: @api/Python-Service/app/regression/predictions.py @api/Python-Service/app/regression/verification.py @api/Python-Service/app/regression/store.py
   - covers: agent-change-verification#12
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_verification.py -k prediction` passes
   - proof: `python -m pytest tests/test_regression_verification.py -k prediction` in the `api-python-api` image @ 92e2ea9

9. [x] T9 Read JUnit XML uploads and turn failing tests into findings

   - files: @api/Python-Service/app/regression/junit.py @api/Python-Service/app/tests/test_regression_test_results.py
   - covers: agent-change-verification#13-16, agent-change-verification#F4
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_test_results.py` passes
   - proof: `python -m pytest tests/test_regression_test_results.py` in the `api-python-api` image @ 92e2ea9

10. [x] T10 Add IDE routes and MCP tools `get_impact` and `submit_test_results`

   - files: @web/src/server/ideRoutes.ts @ide/mcp/dia_mcp.py
   - covers: agent-change-verification#12, agent-change-verification#14
   - done when: web `npx tsx --test tests/ideRoutes.test.ts` and `python3 -m unittest ide/mcp/test_dia_mcp.py` pass
   - proof: `npx tsx --test tests/ideRoutes.test.ts` and `python3 -m unittest ide/mcp/test_dia_mcp.py` @ 92e2ea9

### Phase 4: Dependency and boundary diff

11. [x] T11 Add `MODULE_BOUNDARIES` and the module dependency diff over the stored graph

   - files: @api/Python-Service/app/regression/structure_diff.py @api/Python-Service/app/inspection/graph.py @api/Python-Service/app/agent/plugins/frameworks/symfony/modules.py @api/Python-Service/app/agent/plugins/frameworks/laravel/modules.py
   - covers: dependency-and-boundary-diff#1-5, dependency-and-boundary-diff#11-12, dependency-and-boundary-diff#F1-F2
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_structure_diff.py` passes
   - proof: `python -m pytest tests/test_regression_structure_diff.py` in the `api-python-api` image @ b614437

12. [x] T12 Add versioned boundary rules, their findings in the gate, and the rules UI

   - files: @api/Python-Service/app/regression/boundaries.py @api/Python-Service/app/release/gate.py @web/src/components/regression/RegressionBoundaries.vue @web/src/server/regressionRoutes.ts
   - covers: dependency-and-boundary-diff#6-10, dependency-and-boundary-diff#13, dependency-and-boundary-diff#F3
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_regression_boundaries.py` and web `npx tsx --test tests/regressionRoutes.test.ts` pass
   - proof: `python -m pytest tests/test_regression_boundaries.py` in the `api-python-api` image and `npx tsx --test tests/regressionRoutes.test.ts` @ b614437

### Phase 5: End-to-end with a coding agent

13. [ ] T13 Run a real coding agent through the MCP server on a synced working tree

   - files: none (verification only)
   - covers: the Conformance examples of both specs; milestone steps 9–11 of the platform document
   - done when: a Claude Code or Codex session calls `get_impact`, edits a synced working tree, uploads test results and gets a verdict from `validate_changes`
   - proof: — (partly met; see Clarifications 2026-12-04 and Waiting on)

## Acceptance Criteria

- An agent with only an IDE token and the MCP server can verify an uncommitted change and get `pass`, `attention`, `block` or `incomplete` with reasons.
- A change that breaks a response field while its intent says contract `none` is verdict `block`, with the contract item cited.
- A failing uploaded test covering changed code blocks; no upload shows tests `not_run`, never passed.
- A new forbidden module edge with severity `error` blocks; one already present in the base is advisory.
- Re-asking the same verification gives the same verdict, finding ids and provenance.
- DIA never builds, runs or edits project code.
- Python regression, gate, tool and capability suites pass apart from the 2 failures that `release.1.1.2` already has; web `npm test`, `npm run lint` and `npx vite build` pass.

## Dependencies

- @.archcore/regression/coding-agents-verify-changes-through-mcp-over-ide-tokens.adr.md, @.archcore/regression/working-trees-are-verification-candidates.adr.md, @.archcore/regression/test-results-are-ingested-never-run.adr.md: the three decisions.
- @.archcore/release/release-readiness-gate.spec.md: finding rules reused for verdicts.
- @.archcore/agent-tools/change-impact-analysis.spec.md: predictions and graph edges.
- Hazard: the release gate and verification diverge if each keeps its own finding rules → T3 moves the rules into one shared function both call.
- Hazard: working-tree retention removes superseded candidates → F3 keeps reports and marks them.
- Hazard: provenance versions missing from some analyzers → T2 records `unknown` explicitly rather than omitting the field.

## Waiting on

- A live run with a real agent session and the desktop helper's working-tree sync: it needs `claude mcp add` in the user's configuration and a sync grant. (owner: user)

- Confirmation that a personal IDE token may start a verification and upload test results when its owner operates the project. This widens "IDE tokens are read-only" by one action, and Phase 2 depends on it. (owner: user)

## Clarifications

- 2026-12-04: all phases implemented on `feature/agent-verification`, cut from `release.1.1.2` 1dd0064 in a scratch monorepo clone, one commit per phase (3bf6dd1, ef470b8, 92e2ea9, b614437, e33afa8). Published as PR #48 into `release.1.1.2`: https://github.com/aminmh/developer-intelligence-assistant/pull/48. The user gave no base branch; `release.1.1.2` was the newest release branch.
- 2026-12-04, as built:
  - The MCP server is stdlib-only Python (`ide/mcp/dia_mcp.py`), like the CI step.
  - The JUnit reader is `regression/junit.py`, not `test_results.py`, because pytest collects `test_*.py`.
  - The gate's finding rules were already shared (`findings_from_report`); `_checks` became public `checks_for`, and `new_finding` was added for intent, test and prediction findings.
  - The gate gained a `boundaries` check, and `POLICY_VERSION` is 2.
  - Personal tokens of project operators start verifications and upload results, per the open assumption in the agent-access decision record.
- 2026-12-04, end-to-end check on pizza-builder.
  - Setup: a side API serving only regression routes (the rest forwarded to `python_api`) and the branch's web server in development auth. `ide/mcp/dia_mcp.py` was driven over stdio with an IDE token; the candidate was commit `ff569073` against its parent.
  - `get_impact` (`app/Models/`): 50 seeds, 30 dependents, 9 routes.
  - `validate_changes`: pass, with 86 advisory findings. A failing unlinked test upload changed it to attention. A rule forbidding Controller → `app/Domain*` changed it to block, citing `app/Http/Controllers → app/Domain`.
  - Found and fixed in e33afa8: prediction paths did not match below the archive folder; a partly provided capability read as missing.
  - The test rows and the rule were deleted from the local store afterwards.
  - Not run live: a real agent session, working-tree sync, and the model review (no model reachable).
- 2026-12-04, checks: the full Python suite gave 2,183 passed on the branch against 2,132 on `release.1.1.2`, with the same 40 failures and 2 collection errors on both. Every web test file gave 205 against 201 passed, with the same 9 failures on both. `npm test` only runs `tests/auth/`, because its glob needs globstar.

## Declared Delta

- create spec agent-change-verification
- create spec dependency-and-boundary-diff
- create adr coding-agents-verify-changes-through-mcp-over-ide-tokens
- create adr working-trees-are-verification-candidates
- create adr test-results-are-ingested-never-run
- none spec regression-check — evidence rules unchanged; verification packages them
- change spec release-readiness-gate — `checks_for` and `new_finding` are shared with verification (T3). Outcomes did change (T12): a `boundaries` check, boundary rules of severity `error` block, and `POLICY_VERSION` is 2. The spec was amended at the 2026-12-05 review.
- change adr release-gate-blocks-only-on-confirmed-findings — unplanned: boundary rules became a third deterministic blocking source (amended 2026-12-05).
- change spec regression-report-triage — unplanned: a `dependencies` rows section and a broken-boundary-rule attention kind (amended 2026-12-05).
