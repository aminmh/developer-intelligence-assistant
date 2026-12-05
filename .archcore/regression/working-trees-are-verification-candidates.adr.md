---
title: "Working Trees Are Verification Candidates, Compared with Their Base Commit"
status: draft
tags:
  - "api"
  - "code-quality"
---

## Context

A coding agent's changes are usually uncommitted while it works. The regression check needs two indexed revisions with commit SHAs (@api/Python-Service/app/regression/service.py `resolve_pair`), and Code Quality refuses working-tree revisions (@api/Python-Service/app/code_quality/index_readiness.py). The desktop helper already uploads a developer's working tree as an indexed revision `wt_<sha256>` with `base_commit_sha` and `parent_revision_id` (@api/Python-Service/app/telemetry/working_tree.py, @api/Python-Service/app/telemetry/registry.py).

## Decision

- A regression check and an agent verification may take a ready working-tree revision as the candidate.
- Without a named base, the base is the ready revision of the working tree's `base_commit_sha`.
- A working tree is never a base, and never a release-gate candidate: the gate judges commits.
- The report records the working tree's tree signature, so a result is tied to exact file contents.

Decided by the user on 2026-12-04 ("Working tree vs its base").

## Alternatives Considered

- **Commits only.** Rejected: an agent would have to commit or push before every verification, which slows its edit loop.
- **Uploaded patch applied to the base archive.** Rejected: it needs a new apply-and-index path, while working-tree sync already exists.

## Consequences

- Verification needs the desktop helper's grant for that folder.
- Only the newest working tree per project stays live, so an older verification can lose its candidate. Its report stays, marked `candidate_superseded`.
- Equivalence review and replay work as for commits; release-gate acceptances never apply to working trees.
