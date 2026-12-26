---
title: "Front-End Tool Reports: CI Uploads, Checks, Coupling and Bundle Growth"
status: accepted
tags:
  - "code-quality"
  - "frontend"
---

## Purpose & Scope

Normative for the reports a project's CI uploads per commit (ESLint, `tsc`, axe, `npm audit`, `npm outdated`, bundle stats), how they join the front-end checks of the revision built from that commit, how bundle size grows between two commits, and the module coupling the UI map measures. Dependents: the front-end checks view and API, the release gate (Phase 5), coding agents, and the release-gate CI step (@ide/ci/release-gate/).

Not covered: running any tool inside Developer Assistant, and source maps or per-module bundle attribution.

## Surface

- Upload: `POST /api/ide/projects/{project}/tool-reports` in @web/src/server/ideRoutes.ts, JSON `{commit, kind, report}`; `kind` is `eslint`, `tsc`, `axe`, `npm-audit`, `npm-outdated` or `bundle`; `report` is the tool's JSON output, or text for `tsc`.
- Parsing, storage and bundle growth: @api/Python-Service/app/projects/ui_source/frontend_reports.py, served from @api/Python-Service/app/routers/project_settings.py.
- Checks: `checks_for_revision` in @api/Python-Service/app/projects/frontend/service.py gains findings with `tool`, and `tool_reports`: per tool `{measured, uploaded_at}`.
- Severity: ESLint 2 is `ERROR`, 1 `WARNING`, in `accessibility` for `jsx-a11y/` and `vuejs-accessibility/` rules, `security` for `security/` rules and `no-eval`, else `maintainability`; `tsc` errors are `reliability` `ERROR`; axe `critical` and `serious` are `ERROR`, `moderate` `WARNING`, `minor` `INFO`; audit `critical` and `high` are `ERROR`, `moderate` `WARNING`, else `INFO`, in `security`; outdated by a major version is `maintainability` `WARNING`, else `INFO`.
- UI map `coupling`: `fan_in` and `fan_out` (top 20 modules each), `cycles` (at most 50), from @api/Python-Service/app/projects/ui_source/ui_map.py.

## Normative Behavior

1. WHEN a project CI token or an operator's personal token posts a report for a full commit SHA, the web server MUST forward it.
2. WHEN a report arrives, the service MUST store its normalized rows per project, commit and kind, replacing that kind's earlier report.
3. The service MUST store normalized rows only, never the uploaded report itself.
4. WHEN front-end checks are read for a revision, the service MUST add the findings of the stored reports for its commit, with their `tool`.
5. WHEN front-end checks are read, the service MUST list each tool as measured or not, with the upload time when measured.
6. WHEN the service maps report entries to findings, it MUST use the severity and area table in Surface.
7. WHEN the UI map is built, the extractor MUST record each module's fan-in and fan-out over resolved imports, and each import cycle.
8. WHEN a bundle report arrives, the service MUST record each asset's bytes from webpack `stats.json` or `{assets: [{name, size}]}`.
9. WHEN bundle growth is asked for two commits, the service MUST return both totals, the change, and added, removed and changed assets.
10. WHEN the service compares bundle assets, it MUST match their names with content hashes removed.
11. WHEN the release-gate CI step is given report paths, it MUST upload each existing file with the commit, skipping missing files.

## Constraints & Invariants

- A tool without a report for the commit MUST read `measured: false`, never as a tool that found nothing.
- Changed assets MUST be ordered by the absolute size change, largest first.
- A cycle MUST list each module once, in import order.

## Failure Behavior

1. IF a report does not parse as its kind, THEN the service MUST refuse it with 400 naming the kind.
2. IF a report exceeds 20 MB, THEN the web server MUST refuse it with 413.
3. IF either commit has no bundle report, THEN bundle growth MUST answer `measured: false` for it, never a zero size.
4. IF a teammate token posts a report, THEN the web server MUST refuse it with 403.

## Conformance

An implementation conforms when it satisfies every MUST clause, invariant and failure rule above.

Given an ESLint report with a `jsx-a11y/alt-text` error for the indexed commit,
When the revision's front-end checks are read,
Then they hold that finding in `accessibility` as `ERROR` with `tool` `eslint`, and `eslint` reads measured.

Check map (web: `npx tsx --test`; pytest in the `python_api` container; CI step with `python3 -m unittest`):
- 1, F2, F4: `web/tests/ideToolReportRoutes.test.ts`
- 2-3, 8, F1: `tests/test_frontend_reports.py` `parse_and_store`
- 4-6: `tests/test_frontend_reports.py` `checks_include_uploads`
- 7: `tests/test_frontend_ui_map.py` `module_coupling`
- 9-10, F3: `tests/test_frontend_reports.py` `bundle_growth`
- 11: `ide/ci/release-gate/test_release_gate_step.py` `ToolReportUploadTest`