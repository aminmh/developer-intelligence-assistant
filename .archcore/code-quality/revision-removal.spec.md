---
title: "Project revision removal"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Purpose & Scope

Remove one immutable revision and its application-owned source and index data while preserving other revisions and shared project settings.

## Surface

- Removal service: @api/Python-Service/app/index/revision_removal.py, in the core. A feature registers what it stores per revision through `remove_with_revision` in its entry file, also while its module is off; Code Quality registers its assessment reports (@api/Python-Service/app/code_quality/module.py).
- Authorized route: @api/Python-Service/app/routers/revisions.py and @web/src/server/codeQualityRoutes.ts.
- Command-line removal: @scripts/prune-indexed-revisions.sh (`just php-otel-prune`), through the authorized route.
- Confirmation and selection: @web/src/components/CodeQualityView.vue.
- Retention (automatic removal): @api/Python-Service/app/telemetry/retention.py, run by the index worker loop in @api/Python-Service/app/main.py; settings in Project access (@web/src/App.vue). A feature registers the revisions it needs kept through `keep_revisions` in its entry file, also while its module is off: Code Quality its reported revisions and project handoff its active holds (@api/Python-Service/app/handoff/holds.py).

## Normative Behavior

1. WHEN a project administrator confirms removal, the service MUST scope cleanup to the selected project and revision.
2. WHEN removing a revision, the service MUST remove its stored source archives, graph nodes, vector data, and assessment reports.
2a. WHEN removing a revision, the core MUST remove the UI map graph of each of its application folders, also while the front-end module is off.
3. WHEN runtime storage is configured, the service MUST remove supported revision-scoped telemetry records.
4. WHEN an indexing, assessment, or rebuild job holds the revision lock, the service MUST reject removal for retry.
5. WHEN a storage operation or a feature's registered removal fails, the service MUST retain a non-ready revision record for retry.
6. WHEN removal succeeds, the service MUST remove the revision registry record.
6a. A script outside the API process MUST remove a revision through the authorized route, because only the API process holds the features' registered removals.
7. WHEN removal succeeds and no other revision has the same source archive checksum, the service MUST remove the archive's stored repo map, code-tools source cache and stored LSP export.
8. WHEN retention selects ready revisions, it MUST remove only those beyond the project's `keep_latest` (default 3, minimum 1) newest non-working-tree revisions and beyond the newest working-tree revision.
8a. WHEN a newer revision is ready, retention MUST remove an older failed or cancelled revision, unless it is pinned, has an assessment report, has a running deployment or has an active handoff hold.
9. WHEN retention runs, it MUST NOT remove the project's latest ready revision, a revision with an assessment report, a revision with a running deployment, a revision pinned in Project access, a Git source's last synced revision, a revision held by an active handoff hold (project-handoff-and-re-entry spec, clause 34).
9a. (Removed with the release gate: @.archcore/release/release-gate-is-removed.adr.md.)
10. WHEN retention runs, it MUST run between index jobs and leave a busy or failing revision for the next pass.
11. WHEN removal of a revision with a running background index stage is requested, the service MUST stop that stage and then remove the revision and its stage records.

## Constraints & Invariants

Shared project settings and other revisions remain available. Runtime tables must expose revision identity for scoped deletion. External analyzer data is outside the local removal surface.

## Failure Behavior

1. IF a running deployment uses the revision, THEN the service MUST reject removal.
2. IF cleanup is incomplete, THEN the API MUST report failure and permit retry.
3. IF the assessment reports or the handoff holds cannot be read, THEN retention MUST select no new revision of that project in this pass, log it, and still finish interrupted removals.

## Conformance

Clause 11: `test_revision_removal_hooks.py::test_removal_stops_background_stage`. A background stage does not hold the revision lock of clause 4; see @.archcore/knowledge-base/staged-indexing.spec.md.

Verification covers authorization, confirmation, scoped deletion, active job exclusion, partial failure, and retry. Clause 9, and failure 3 for handoff holds: @api/Python-Service/app/tests/test_retention.py. Clause 5 for registered removals, and what each feature registers: @api/Python-Service/app/tests/test_revision_removal_hooks.py. Clause 2a: the same file, and against a real graph @api/Python-Service/app/tests/test_neo4j_integration.py. Clause 6a, and that app imports in shell scripts exist: @scripts/tests/test_scripts.py.