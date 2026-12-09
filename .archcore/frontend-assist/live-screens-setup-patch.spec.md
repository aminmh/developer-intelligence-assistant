---
title: "Live Screens Setup Patch: Automated Setup for a Front End and Its Back End"
status: draft
tags:
  - "frontend"
  - "runtime-telemetry"
---

## Purpose & Scope

Normative for the setup Developer Assistant builds so screen views reach a front end's Live tab without hand edits: the changes to the front end and to the back end that relays its views, delivered as a patch per repository, through the MCP tool `setup_live_screens`, or applied on the developer's computer by the local desktop helper. Dependents: developers in the Live tab, coding agents, and the desktop helper.

Not covered: what the snippet records and how the relay forwards it (the browser telemetry RFC), and the setup checks (live-screens-for-front-end-projects spec).

## Surface

- Builder: @api/Python-Service/app/projects/frontend/live_setup.py, `setup_changes(frontend, backend=None)` returning `{backend, how_found, projects: [{project_id, revision_id, commit_sha, files, diff}], commands, env, manual}`.
- Routes: `GET /api/projects/:p/screens-setup/patch?backend=<id>`, JSON or `format=patch` for one repository.
- MCP: `setup_live_screens {project, backend?}` in @ide/mcp/dia_mcp.py.
- Live tab: download per repository, the `git apply --3way` command, and a back-end picker; "Apply on this computer" on local installs.
- Desktop helper: plan and apply endpoints in @api/telemetry-dev/runtime_setup.py, approved per the runtime-setup-in-browser-with-desktop-approval ADR.
- Edits: one new screen-names file, a hook line in the boot file, the snippet tag in the page file, a dev-server proxy for `/_indexer`; the back end's package requirement, its framework hook, and `.env.example` lines.

## Normative Behavior

1. WHEN changes are requested, the builder MUST find the back end among projects providing a contract the front end consumes.
2. IF no single providing project exists, THEN the builder MUST require the caller to name the back end.
3. WHEN changes are built, the builder MUST build each project's diff against its newest ready revision and name that commit.
4. WHEN the front end is changed, the builder MUST add one screen-names file and at most one hook line per edited file.
5. WHEN the screen-names file is written, it MUST report the route template the framework resolves, never a URL.
6. WHEN the front end has a dev-server configuration, the builder MUST route `/_indexer` to the back end.
7. WHEN the back end uses Laravel, Symfony or plain PHP, the builder MUST add the package and that framework's hook.
8. WHEN the back end is changed, the builder MUST add the browser settings to `.env.example`, naming the front-end project.
9. WHEN changes are returned, the response MUST list the commands that finish the setup and the `.env` lines.
10. WHEN a project already holds a change, the builder MUST leave that file unchanged.
11. IF a user cannot open the back-end project, THEN the route MUST return the front end's changes only.
12. WHEN `setup_live_screens` answers, the MCP server MUST return the diffs, the commands, the `.env` lines, and the check to run after.
13. WHEN a developer applies changes on their computer, the helper MUST read the checkout folder the developer names.
14. WHEN the helper applies changes, it MUST first show the files it will change and obtain the desktop approval.

## Constraints & Invariants

- The builder MUST NOT change `.env` or any file outside the two projects.
- The browser MUST NOT write files; local changes go through the desktop helper only.
- Generated code MUST be built from validated project IDs only.
- A diff MUST apply with `git apply` to the commit it names.

## Failure Behavior

1. IF the builder cannot find an edit point, THEN it MUST leave that file unchanged and add a manual step naming it.
2. IF the back end is not PHP, THEN the builder MUST change the front end only and say the relay needs PHP.
3. IF a file changed after the helper's preview, THEN the helper MUST refuse to apply.

## Conformance

An implementation conforms when it satisfies every MUST clause, invariant and failure rule above.

Given `skiplanner-web` (Angular 15, `bootstrapModule(AppModule)` in `src/main.ts`) served by the Laravel project `skiplanner`,
When the developer downloads the setup patches,
Then the front-end diff adds `src/app/indexr-screens.ts`, one hook in `src/main.ts`, the tag in `src/index.html` and the proxy,
And the back-end diff adds the Laravel package to `composer.json` and three lines to `.env.example`.

Check map (pytest in the `python_api` container; web with `npx tsx --test`; MCP with `python3 -m unittest`; helper with `python3 -m unittest` in `api/telemetry-dev`):
- 1-3, F2: `tests/test_live_setup.py` `serving_backend`
- 4-6, 10, F1: `tests/test_live_setup.py` `frontend_changes`
- 7-9: `tests/test_live_setup.py` `backend_changes`
- 11: `web/tests/liveSetupPatch.test.ts`
- 12: `test_dia_mcp.SetupLiveScreensTest`
- 13-14, F3: `test_runtime_setup_flows.LiveSetupApplyTest`