---
title: "Reading the Release Gate by Branch Name"
status: draft
tags:
  - "actor:user"
  - "component:release-gate"
---

## Subject

The release gate panel and its read route, illustrating @.archcore/release/release-gate-branch-input.spec.md clauses 1-6 and 8-12, and failure clauses 1 and 4. Operators read it to compare branches without copying commit SHAs; reviewers use it to check the panel.

## Actors

| Actor | Who they are | What they want |
|---|---|---|
| Operator | A project operator about to merge a feature branch | Know whether the branch may replace `main` without looking up commits |

## Flows

### Operator

Anchors: @web/src/components/release/ReleaseGate.vue, @web/src/utils/releaseGate.ts, @api/Python-Service/app/release/http.py

1. Operator opens the release gate; both dropdowns list the repository's branches, `main` first.
2. Operator sees `main` preselected as the baseline, because nothing is deployed yet.
3. Operator searches the candidate list for `feature/x`; its option shows "will be indexed".
4. Operator selects `feature/x` and reads the gate; the panel shows the outcome and both resolved commits.
5. Operator pushes a new commit to `feature/x` and reads again; the panel shows "Incomplete, indexing".
6. Operator reads again after indexing; the panel compares the new commit.

Extensions:

- 1a. Operator opens the panel with the desktop helper stopped; the dropdowns list only indexed branches, with the reason.
- 2a. Operator sees the deployed commit preselected when production has one.
- 4a. Operator types a full SHA instead of choosing a branch; the panel reads that commit as before.
- 4b. Operator types a branch that exists nowhere; the panel shows `branch_unknown`.

## Examples

Background:
Given the project had a Git source on `main` with commit A indexed.
And `feature/x` had commit B on the remote.

### Choosing branches from the dropdowns

Illustrates: 9, 10, 11

Given commit A was the newest indexed revision of `main`.
When the operator opened the release gate.
Then both dropdowns listed `main` first, marked indexed at A.
And `feature/x` appeared at B, marked "will be indexed".

### Opening the panel without the helper

Illustrates: F4

Given the desktop helper was not running.
When the operator opened the release gate.
Then the dropdowns listed only `main`.
And a note said the repository's branches need the helper.

### Reading an unindexed feature branch

Illustrates: 5

Given commit B was not indexed.
When the operator read the gate with candidate `feature/x` and baseline `main`.
Then the outcome was `incomplete` with reason `branch_indexing`.
And commit B was queued for indexing.

### Reading after the branch is indexed

Illustrates: 1, 2, 6

Given commit B was indexed.
When the operator read the gate with candidate `feature/x` and baseline `main`.
Then the answer compared A with B.
And it named `feature/x` at B and `main` at A.

### Naming a missing branch

Illustrates: F1

Given no revision or remote head existed for `feature/gone`.
When the operator read the gate with candidate `feature/gone`.
Then the outcome was `incomplete` with reason `branch_unknown`.

## Open Questions

- Should the candidate preselect the branch with the newest push?

## Clarifications

- 2026-12-07: the user asked for both sides to be chosen from a branch dropdown; this answers the earlier question about suggesting branch names.
