---
title: "Read the Release Gate by Branch Name"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Goal

Implement @.archcore/release/release-gate-branch-input.spec.md. In the gate panel a developer picks the baseline and the candidate from branch dropdowns; CI jobs and agents can name branches too. The gate resolves each branch to one indexed commit per read and says which.

Baseline (2026-12-07, `release.1.2.1` 512afe3; rebased onto `release.1.2.2` 70742f3):
- Every gate route requires full 40- or 64-character SHAs (@web/src/server/releaseGateRoutes.ts, @web/src/utils/releaseGate.ts `gatePath`, @api/Python-Service/app/release/http.py `validate_commit`).
- Revisions record their branch and commit time in `commit` metadata (@api/Python-Service/app/telemetry/commit_meta.py, @api/Python-Service/app/telemetry/registry.py).
- Git source sync fetches only the configured branch; `fetch_branch_snapshot` already takes any branch (@api/Python-Service/app/telemetry/git_source.py).
- `inspect_remote` already lists up to 500 remote branches with head commits, default first, for the Git source tab (@api/Python-Service/app/telemetry/git_source.py).

## Tasks

### Phase 1: Branch resolution and input

1. [x] T1 Resolve a branch name to its newest ready commit revision from commit metadata

   - files: @api/Python-Service/app/release/branches.py @api/Python-Service/app/tests/test_release_branches.py
   - covers: release-gate-branch-input#1-2, release-gate-branch-input#6
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_branches.py -k resolve` passes
   - note: the registry needed no change; `project_revisions` already carries each revision's `commit.branch`
   - proof: `pytest tests/test_release_branches.py -k resolve` @ 74edb1a

2. [x] T2 Accept branch parameters on the gate routes and refuse mixed or invalid input

   - files: @api/Python-Service/app/release/http.py @web/src/server/releaseGateRoutes.ts @web/src/server/ideRoutes.ts @web/tests/releaseGateRoutes.test.ts
   - covers: release-gate-branch-input#3, release-gate-branch-input#F3
   - done when: `npx tsx --test tests/releaseGateRoutes.test.ts` passes "accepts a branch or a commit, not both"
   - proof: `npx tsx --test tests/releaseGateRoutes.test.ts` @ b55178f

3. [x] T3 Fetch and index an unindexed branch head when the gate names it

   - files: @api/Python-Service/app/release/http.py @api/Python-Service/app/telemetry/git_source.py @api/Python-Service/app/telemetry/http.py @web/src/server/releaseGateRoutes.ts @web/src/server/ideRoutes.ts @web/server.ts @api/Python-Service/app/tests/test_release_branches.py
   - covers: release-gate-branch-input#4-5, release-gate-branch-input#F1-F2
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_branches.py -k remote_head` passes
   - note: only the web server can read the Git token, so it asks the API for each named branch's head (`POST /telemetry/git/projects/{p}/branch-head`) and passes the head to the gate
   - proof: `pytest tests/test_release_branches.py -k remote_head` @ 5607254

4. [x] T4 Queue statuses on the commit a branch resolved to

   - files: @api/Python-Service/app/release/http.py @api/Python-Service/app/tests/test_release_branches.py
   - covers: release-gate-branch-input#7
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_branches.py -k status` passes
   - note: no code change was needed, so the check could not fail first. Gate reads never queue statuses; indexing queues them on commits. The test pins that invariant, and spec clause 7 now states it
   - proof: `pytest tests/test_release_branches.py -k status` @ 7d59aad

5. [x] T5 List a project's branches, merging remote heads with indexed revisions

   - files: @api/Python-Service/app/release/branches.py @api/Python-Service/app/release/http.py @web/src/server/releaseGateRoutes.ts @web/tests/releaseGateRoutes.test.ts
   - covers: release-gate-branch-input#9-10, release-gate-branch-input#F4
   - done when: `npx tsx --test tests/releaseGateRoutes.test.ts` passes "lists remote and indexed branches"
   - proof: `npx tsx --test tests/releaseGateRoutes.test.ts` @ e30b1a5

6. [x] T6 Fill searchable baseline and candidate dropdowns from the branch list

   - files: @web/src/utils/releaseGate.ts @web/src/components/release/ReleaseGate.vue @web/tests/releaseGate.test.ts
   - covers: release-gate-branch-input#6, release-gate-branch-input#8, release-gate-branch-input#11-12
   - done when: `npx tsx --test tests/releaseGate.test.ts` passes "branch dropdowns choose each side"
   - note: `npm run lint`, `vue-tsc` and `npx vite build` pass; not checked in a browser yet
   - proof: `npx tsx --test tests/releaseGate.test.ts` @ c4b1ae9

### Phase 2: Fetch prompts and replacing a revision

Added 2026-12-07 from the user's request (spec clauses 13-18, F5), on `release.1.2.2` with #71.

7. [x] T7 Let the API answer branch_not_indexed without fetching, and say when no Git source exists

   - files: @api/Python-Service/app/telemetry/http.py @api/Python-Service/app/release/http.py @api/Python-Service/app/tests/test_release_branches.py
   - covers: release-gate-branch-input#14, release-gate-branch-input#F1
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_branches.py -k fetch_mode` passes
   - proof: `pytest tests/test_release_branches.py -k fetch_mode` @ 4a6cb34

8. [x] T8 Pass the panel's fetch mode through and add the operator fetch route

   - files: @web/src/server/releaseGateRoutes.ts @web/tests/releaseGateRoutes.test.ts
   - covers: release-gate-branch-input#5, release-gate-branch-input#16
   - done when: `npx tsx --test tests/releaseGateRoutes.test.ts` passes "fetches only when the read may"
   - proof: `npx tsx --test tests/releaseGateRoutes.test.ts` @ 1fea54c

9. [x] T9 Ask, replace or prompt to connect in the gate panel by picker state

   - files: @web/src/utils/releaseGate.ts @web/src/components/release/ReleaseGate.vue @web/tests/releaseGate.test.ts @api/Python-Service/app/telemetry/http.py
   - covers: release-gate-branch-input#13, release-gate-branch-input#15, release-gate-branch-input#17-19, release-gate-branch-input#F5
   - done when: `npx tsx --test tests/releaseGate.test.ts` passes "asks or fetches by picker state"
   - note: also makes a fetch already in flight read as `fetching` in ask mode, so the question is not asked twice; a pending replacement lives in the open panel only, so a reload before the new revision is indexed keeps the old revision
   - note: `npm run lint`, `vue-tsc` and `npx vite build` pass; not checked in a browser yet
   - proof: `npx tsx --test tests/releaseGate.test.ts` @ 2c9423c

10. [x] T10 Report each pending head's index progress and show it as progress bars in the panel

   - files: @api/Python-Service/app/release/http.py @api/Python-Service/app/tests/test_release_branches.py @web/src/utils/releaseGate.ts @web/src/components/release/ReleaseGate.vue @web/tests/releaseGate.test.ts
   - covers: release-gate-branch-input#20-21
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_release_branches.py -k progress` passes
   - note: web `tests/releaseGate.test.ts` "shows progress while waiting" covers clause 21; not checked in a browser during a real index yet
   - proof: `pytest tests/test_release_branches.py -k progress` @ 5c6a3e4

## Acceptance Criteria

- `candidate_branch=feature/x&baseline_branch=main` compares the newest indexed commits of both branches and names them.
- Both panel dropdowns list the repository's branches with their indexed state; with the helper stopped they list indexed branches and say why.
- A branch whose remote head is not indexed returns `incomplete` with `branch_indexing` and queues that head for indexing; the next read after indexing compares it.
- Statuses and gate links always carry the resolved commit, never the branch name.
- Every existing commit-SHA request behaves as before.
- Python release suites, web route tests, `npm run lint` and `npx vite build` show no new failures.

## Dependencies

- @.archcore/release/release-readiness-gate.spec.md: the gate whose inputs this widens.
- Hazard: a branch head moves between reads → each answer names the resolved commit, and statuses go on that commit only.
- Hazard: an on-demand fetch per read could flood indexing → a fetch starts only when the remote head is not already indexed or queued.

## Declared Delta

- create spec release-gate-branch-input
- create scenario release-gate-branch-input
- amend spec release-readiness-gate — gate requests may name a branch per side, resolved per read to one commit
