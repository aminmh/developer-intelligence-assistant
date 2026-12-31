---
title: "Agent Change Verification: Verdict, Intent, Test Results and Provenance"
status: draft
tags:
  - "api"
  - "code-quality"
---

## Purpose & Scope

Normative for verifying one change a coding agent made: DIA compares a candidate revision with its base, checks it against the agent's declared intent and uploaded test results, and returns one verdict with evidence. It is the regression check (@.archcore/regression/regression-check.spec.md) packaged for agents, per @docs/Agent-Independent Engineering Intelligence Platform.md §3.5, §10 (`validate_changes`) and Phase 8.

Dependents: coding agents through the MCP server (@.archcore/regression/coding-agents-verify-changes-through-mcp-over-ide-tokens.adr.md); the Tests tab of Code Quality.

Covered: verification requests, intent and predicted impact, verdicts, test results, provenance, the HTTP and MCP surface.

Not covered: module and boundary findings (@.archcore/regression/dependency-and-boundary-diff.spec.md), running tests (@.archcore/regression/test-results-are-ingested-never-run.adr.md), upgrade planning.

## Surface

- Python: @api/Python-Service/app/regression/verification.py, `provenance.py`, `junit.py`, `predictions.py`; routes `POST /projects/{p}/verifications`, `GET /projects/{p}/verifications/{id}`, `POST /projects/{p}/verifications/{id}/test-results`, `POST /projects/{p}/impact-predictions`.
- Web: the same four under `/api/ide/projects/:projectId/` in @web/src/server/ideRoutes.ts; predictions need project read access only.
- Candidate: a revision id, `working_tree` (the project's newest ready working tree) or a commit SHA (that commit's ready revision).
- MCP tools: `validate_changes(project, base?, intent?)`, `get_verification(id)`, `get_impact(project, paths|symbols)`, `submit_test_results(id, junit_xml)`.
- Intent fields: `summary`, `paths[]`, `symbols[]`, `contract` (`none`, `additive`, `breaking`), `prediction_id` (from `get_impact`).
- Verification fields: `verification_id`, `check_id`, `candidate` (`revision_id`, `commit_sha` or `tree_signature`), `base`, `state`, `verdict` (`pass`, `attention`, `block`, `incomplete`), `reasons[]`, `findings[]`, `scope` (`outside_intent[]`, `predicted_untouched[]`), `tests` (`to_run[]`, `results`), `provenance`.
- Finding fields, from @api/Python-Service/app/regression/findings.py: `finding_id`, `acceptance_key` (the same evidence on another check shares it), `category`, `severity` (`blocker`, `high`, `medium`, `low`), `confidence`, `effect` (`blocks`, `needs_acceptance`: a person should review it, `advisory`), `origin` (`confirmed_source`, `inferred`), `summary`, `evidence[]`.

## Normative Behavior

1. WHEN a verification is requested, the verification service MUST resolve the candidate as a ready commit or working-tree revision.
2. WHEN no base is named, the verification service MUST use the ready revision of the candidate's base commit.
3. WHEN a finished check exists for the same base and candidate, the verification service MUST reuse it.
4. WHEN no such check exists, the verification service MUST start a static check and return state `pending`.
5. WHEN the check finishes, the verification service MUST derive findings with the shared finding rules (`findings_from_report`), which the improvement plan also uses.
6. WHEN any finding has effect `blocks`, the verification service MUST return verdict `block`.
7. WHEN nothing blocks and a finding has effect `needs_acceptance`, the verification service MUST return verdict `attention`.
8. WHEN nothing blocks or needs attention, the verification service MUST return verdict `pass` with every unverified item listed.
9. WHEN intent names paths or symbols, the verification service MUST list changed production code outside them in `outside_intent`.
10. WHEN intent declares contract `none` and the check reports a contract change, the verification service MUST add a confirmed finding that blocks.
11. WHEN intent declares contract `additive` and the check reports a breaking change, the verification service MUST add a confirmed finding that blocks.
12. WHEN intent carries a prediction, the verification service MUST list predicted impact items the change never touched and no test covers.
13. WHEN a verification is created, the verification service MUST list tests reaching changed production code in `tests.to_run`.
14. WHEN JUnit XML is uploaded, the test result reader MUST bind each case to the verification, candidate tree signature, uploader and time.
15. WHEN an uploaded test covering changed code fails, the verification service MUST add a confirmed finding that blocks.
16. WHEN no results are uploaded, the verification service MUST report tests `not_run`, never passed.
17. WHEN a report is saved, the regression service MUST record base and candidate SHAs or tree signatures in `provenance`.
18. WHEN a report is saved, the regression service MUST record rule-pack, analyzer, plugin, knowledge-record and policy versions in `provenance`.
19. WHEN the same base, candidate, intent and provenance are asked again, the verification service MUST return the same verdict and finding ids.
20. WHEN `get_verification` answers, the MCP server MUST return the verdict, reasons and at most 20 findings, most severe first.
21. WHEN an IDE request starts a verification or uploads results, the web server MUST require a personal token whose owner operates the project.
22. WHEN an uploaded test fails without reaching changed code, the verification service MUST add a confirmed finding with effect `needs_acceptance`.
23. WHEN a verification lists its checks or unverified items, the verification service MUST name the weakened-test check row `test_changes`; `tests` names only the uploaded test results.

## Constraints & Invariants

- The verdict never comes from a model judgment alone: model and Sentry findings stay `advisory`.
- `incomplete` and `not_run` are never a pass.
- DIA's services never build, run or edit project code. The developer's own agent, started by the local helper, may (@.archcore/frontend-assist/helper-runs-the-developers-agent-after-desktop-approval.adr.md); its change is verified like any other.
- MCP responses carry ids and summaries; full rows come from the paged rows route (@.archcore/regression/regression-report-triage.spec.md).

## Failure Behavior

1. IF the candidate is not ready or not authorized, THEN the verification service MUST refuse it before reading the graph.
2. IF a working tree has no base commit and no base is named, THEN the verification service MUST return `incomplete` with reason `base_unknown`.
3. IF a newer working tree supersedes the candidate, THEN the verification service MUST keep the report and add reason `candidate_superseded`.
4. IF JUnit XML is malformed or over 5 MB, THEN the test result reader MUST refuse it with the parse reason. [assumption: limit]
5. IF the check fails or impact coverage is unavailable, THEN the verification service MUST return `incomplete`.

## Conformance

Given a working tree whose intent declares contract `none` and whose change removes a response field, When verified, Then the verdict is `block` and the finding cites the contract item.

Check map: `test_regression_verification.py` (1–13, 16, 19, F1–F3, F5), `test_regression_test_results.py` (14–15, 22–23, F4), `test_regression_check.py -k provenance` (17–18), web `tests/ideRoutes.test.ts` (21), MCP package tests (20).
