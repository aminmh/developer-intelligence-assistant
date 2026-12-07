---
title: "Release Gate Branch Input: Naming a Branch Instead of a Commit"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Purpose & Scope

Extends @.archcore/release/release-readiness-gate.spec.md so a person, a CI job or an agent can name a branch for the candidate or the baseline instead of a full commit SHA. The gate still judges two exact commits: a branch is resolved to one commit per read, and the answer says which.

Dependents: operators in the gate panel; CI jobs and agents reading the gate through IDE or CI tokens.

Covered: branch parameters, the branch list behind the panel's dropdowns, resolution to a ready revision, fetching an unindexed branch head, the answer's resolved commits.

Not covered: deployment baselines (unchanged), working-tree candidates (never gate candidates, per @.archcore/regression/working-trees-are-verification-candidates.adr.md), syncing more than one branch on a schedule.

## Surface

- Query parameters on `GET /projects/{p}/release-gate` (@api/Python-Service/app/release/http.py), `GET /api/release/projects/:p/gate` (@web/src/server/releaseGateRoutes.ts) and `GET /api/ide/projects/:p/release-gate` (@web/src/server/ideRoutes.ts): `candidate_branch` beside `candidate`, `baseline_branch` beside `baseline`.
- Resolution: @api/Python-Service/app/release/branches.py [assumption: new], reading `commit.branch` and `commit.committed_at` from revision metadata in @api/Python-Service/app/telemetry/registry.py.
- Remote heads: the web server reads the Git token and calls `POST /telemetry/git/projects/{p}/branch-head` (body `branch`, `token`; state `indexed`, `indexing`, `fetching`, `missing` or `unreachable`) per named branch, then passes `candidate_head`, `baseline_head` or `remote_note` to the gate (@web/src/server/releaseGateRoutes.ts `withBranchHeads`). An unindexed head is fetched in the background by `GitSourceService.fetch_branch` (@api/Python-Service/app/telemetry/git_source.py), which leaves the configured branch's status alone.
- Indexed branches: `GET /projects/{p}/release-branches` (@api/Python-Service/app/release/http.py).
- Answer fields added: `candidate.branch`, `baseline.branch`, `remote_note`; baseline `source` gains `branch`.
- Incomplete reasons added: `branch_indexing`, `branch_unknown`.
- Branch list: `GET /projects/{p}/release-branches` in @api/Python-Service/app/release/http.py and `GET /api/release/projects/:p/branches` in @web/src/server/releaseGateRoutes.ts. Each row: `name`, `commit` (remote head or null), `indexed_commit` (newest ready revision or null), `indexed` (true when the two match), `is_default`. Answer fields: `branches[]`, `source` (`remote` or `indexed_only`), `truncated`, `reason`. Remote rows come from `inspect_remote` (@api/Python-Service/app/telemetry/git_source.py), at most 500, default branch first.
- Panel: a searchable Baseline dropdown (the deployed commit, every listed branch, or a typed commit SHA) and a searchable Candidate dropdown (every listed branch or a typed commit SHA) (@web/src/components/release/ReleaseGate.vue, @web/src/utils/releaseGate.ts).

## Normative Behavior

1. WHEN a gate request names a candidate branch, the gate service MUST use that branch's newest ready commit revision as the candidate.
2. WHEN a gate request names a baseline branch, the gate service MUST use that branch's newest ready commit revision with source `branch`.
3. WHEN a request names both a commit and a branch for one side, the web server MUST refuse it with 400.
4. WHEN the project has a Git source, the gate service MUST compare a named branch's remote head with its newest ready revision.
5. WHEN a named branch's remote head is not indexed, the gate service MUST fetch and index it and return `incomplete` with reason `branch_indexing`.
6. WHEN the gate answers for a named branch, the gate service MUST report the branch and the commit it resolved to.
7. WHEN the gate is read by branch, the gate service MUST NOT queue a commit status for that read.
8. WHEN an operator chooses a baseline or a candidate, the web view MUST accept a listed branch or a full commit SHA.
9. WHEN the branch list is requested, the web server MUST merge the remote's branches with the branches of ready revisions.
10. WHEN the branch list answers, the web server MUST mark each branch indexed when its remote head is the newest ready revision.
11. WHEN the panel opens for a project, the web view MUST fill both dropdowns from the branch list.
12. WHEN no deployed or recorded baseline exists, the web view MUST preselect the default branch as the baseline.

## Constraints & Invariants

- The gate judges commits only; a branch is an input, never a stored subject.
- Newest means the latest `committed_at`, then the latest registration. [assumption]
- A working-tree revision never resolves from a branch.
- A branch read is not stable over time: a repeat read after a new push compares the newer commit, and the answer names it.
- Branch names follow the Git source's branch validation.

## Failure Behavior

1. IF a named branch has no ready revision and no remote head, THEN the gate service MUST return `incomplete` with reason `branch_unknown`.
2. IF the remote cannot be reached, THEN the gate service MUST use the newest ready revision and add the reason to the answer.
3. IF a branch name fails validation, THEN the web server MUST refuse the request with 400 and the reason.
4. IF the Git token or the desktop helper is unavailable, THEN the web server MUST list only indexed branches with source `indexed_only` and the reason.

## Conformance

Given `main` indexed at commit A and `feature/x` indexed at commit B, When the gate is read with `candidate_branch=feature/x` and `baseline_branch=main`, Then the answer compares A with B, names both branches and both commits, and queues statuses on B.

Check map: `test_release_branches.py` (1-7, 9, F1-F3), web `tests/releaseGateRoutes.test.ts` (3-5, 9-10, F2-F4), web `tests/releaseGate.test.ts` (8, 11-12).
