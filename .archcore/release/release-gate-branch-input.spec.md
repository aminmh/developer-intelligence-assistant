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

Covered: branch parameters, the branch list behind the panel's dropdowns, resolution to a ready revision, fetching an unindexed branch head (automatically, or after asking when the picker is on an older revision), replacing the picked revision, the answer's resolved commits.

Not covered: deployment baselines (unchanged), working-tree candidates (never gate candidates, per @.archcore/regression/working-trees-are-verification-candidates.adr.md), syncing more than one branch on a schedule.

## Surface

- Query parameters on `GET /projects/{p}/release-gate` (@api/Python-Service/app/release/http.py), `GET /api/release/projects/:p/gate` (@web/src/server/releaseGateRoutes.ts) and `GET /api/ide/projects/:p/release-gate` (@web/src/server/ideRoutes.ts): `candidate_branch` beside `candidate`, `baseline_branch` beside `baseline`.
- Resolution: @api/Python-Service/app/release/branches.py [assumption: new], reading `commit.branch` and `commit.committed_at` from revision metadata in @api/Python-Service/app/telemetry/registry.py.
- Remote heads: the web server reads the Git token and calls `POST /telemetry/git/projects/{p}/branch-head` (body `branch`, `token`; state `indexed`, `indexing`, `fetching`, `missing` or `unreachable`) per named branch, then passes `candidate_head`, `baseline_head` or `remote_note` to the gate (@web/src/server/releaseGateRoutes.ts `withBranchHeads`). An unindexed head is fetched in the background by `GitSourceService.fetch_branch` (@api/Python-Service/app/telemetry/git_source.py), which leaves the configured branch's status alone.
- Indexed branches: `GET /projects/{p}/release-branches` (@api/Python-Service/app/release/http.py).
- Answer fields added: `candidate.branch`, `baseline.branch`, `remote_note`; baseline `source` gains `branch`.
- Incomplete reasons added: `branch_indexing`, `branch_unknown`, `branch_not_indexed` (the remote has a head the read did not fetch). Answer field `git_source` is false when the project has none.
- Fetch modes: the panel reads with `fetch_branches=auto` when the revision picker is on latest and `ask` otherwise; `POST /api/release/projects/:p/branches/fetch` (operators) fetches named heads after the user chose. Replacing removes the picked revision through the existing revision removal route (@.archcore/code-quality/revision-removal.spec.md).
- Branch list: `GET /projects/{p}/release-branches` in @api/Python-Service/app/release/http.py and `GET /api/release/projects/:p/branches` in @web/src/server/releaseGateRoutes.ts. Each row: `name`, `commit` (remote head or null), `indexed_commit` (newest ready revision or null), `indexed` (true when the two match), `is_default`. Answer fields: `branches[]`, `source` (`remote` or `indexed_only`), `truncated`, `reason`. Remote rows come from `inspect_remote` (@api/Python-Service/app/telemetry/git_source.py), at most 500, default branch first.
- Panel: a searchable Baseline dropdown (the deployed commit, every listed branch, or a typed commit SHA) and a searchable Candidate dropdown (every listed branch or a typed commit SHA) (@web/src/components/release/ReleaseGate.vue, @web/src/components/release/BranchPicker.vue, @web/src/utils/releaseGate.ts).

## Normative Behavior

1. WHEN a gate request names a candidate branch, the gate service MUST use that branch's newest ready commit revision as the candidate.
2. WHEN a gate request names a baseline branch, the gate service MUST use that branch's newest ready commit revision with source `branch`.
3. WHEN a request names both a commit and a branch for one side, the web server MUST refuse it with 400.
4. WHEN the project has a Git source, the gate service MUST compare a named branch's remote head with its newest ready revision.
5. WHEN a named branch's remote head is not indexed and the read may fetch, the web server MUST fetch and index it.
6. WHEN the gate answers for a named branch, the gate service MUST report the branch and the commit it resolved to.
7. WHEN the gate is read by branch, the gate service MUST NOT queue a commit status for that read.
8. WHEN an operator chooses a baseline or a candidate, the web view MUST accept a listed branch or a full commit SHA.
9. WHEN the branch list is requested, the web server MUST merge the remote's branches with the branches of ready revisions.
10. WHEN the branch list answers, the web server MUST mark each branch indexed when its remote head is the newest ready revision.
11. WHEN the panel opens for a project, the web view MUST fill both dropdowns from the branch list.
12. WHEN no deployed or recorded baseline exists, the web view MUST preselect the default branch as the baseline.
13. WHEN the revision picker is on the latest revision, the web view MUST read the gate in fetch mode `auto`.
14. WHEN the picker is on an older revision and a named head is not indexed, the gate MUST answer `branch_not_indexed` without fetching.
15. WHEN the gate answers `branch_not_indexed`, the web view MUST ask whether to index a new revision or replace the picked one.
16. WHEN the user chooses a new revision, the web server MUST fetch and index the named heads and keep every existing revision.
17. WHEN the user chooses to replace and the new candidate revision is ready, the web view MUST remove the picked revision and select latest.
18. WHEN a named branch is unknown and the project has no Git source, the web view MUST offer to connect a Git source.
19. WHEN a named head is being fetched or indexed, the gate service MUST return `incomplete` with reason `branch_indexing`.
22. WHEN a user opens either dropdown, the web view MUST list every branch of the branch list, whatever the field already holds.
23. WHEN a user types in an open dropdown, the web view MUST narrow the list to the matching branches.
24. WHEN the branch list fails or is `indexed_only`, the web view MUST show the reason and offer to load the list again.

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
5. IF removing the picked revision is refused or fails, THEN the web view MUST keep the new revision and show the reason.

## Conformance

Given `main` indexed at commit A and `feature/x` indexed at commit B, When the gate is read with `candidate_branch=feature/x` and `baseline_branch=main`, Then the answer compares A with B and names both branches and both commits; no status is queued for the read.

Check map: `test_release_branches.py` (1-7, 9, 14, F1-F3), web `tests/releaseGateRoutes.test.ts` (3-5, 9-10, 16, F2-F4), web `tests/releaseGate.test.ts` (8, 11-13, 15, 17-18, 22-23, F5).

## Clarifications

- 2026-12-07: the user asked that an unindexed branch be synced from the Git source: automatically when the project picker is on the latest revision, and after asking "Do you need a new revision or replace it with the updated version from the Git source?" when it is on an older one.
- 2026-12-07: with no Git source, the gate prompts to connect one (user's choice over fetching from a local checkout).
- 2026-12-26: the user asked that both sides show all branches of the saved Git repository. The native `datalist` hid every branch that did not match the field, so a prefilled commit hid them all (clauses 22-24; 20-21 are kept for the indexing progress work).
- 2026-12-07: "replace" removes the picked revision after the new one is ready (user's choice over keeping it). Revisions stay immutable (@.archcore/knowledge-base/sync-creates-new-revisions-and-reuses-unchanged-vectors.adr.md): the new revision is added, then the old one is removed through the existing removal route, which only project administrators may use.
