---
title: "Automate the Live Screens Setup for a Front End and Its Back End"
status: draft
tags:
  - "frontend"
  - "runtime-telemetry"
---

## Goal

A developer gets screen views into a front end's Live tab without editing files by hand. Developer Assistant builds the changes for the front end and the back end that relays its views, from their indexed source. The developer applies them by downloading a patch, through a coding agent, or with one approval on their own computer. Contract: @.archcore/frontend-assist/live-screens-setup-patch.spec.md. Builds on @.archcore/frontend-assist/live-screens-for-front-end-projects.spec.md (PR #90, merged into `release.1.4.0`). One PR into `release.1.4.0`.

## Context

- Grounding on 2026-12-09: skiplanner-web consumes contract `cs_e7ddb252a…`, which has no provider attached, so finding the back end through contracts fails for it today (spec clause 2: the caller names the back end).
- Laravel is already recognised from `composer.json` in @api/Python-Service/app/projects/structure_profile.py.
- File edits started from the browser go through the desktop helper's approval, per @.archcore/runtime-telemetry/runtime-setup-in-browser-with-desktop-approval.adr.md.
- The setup steps and checks to reuse: @web/src/utils/liveSetup.ts, `screen_setup` in @api/Python-Service/app/telemetry/browser.py.

## Tasks

### Phase 1: Patches for Angular and PHP back ends

1. [x] T1 Find the serving back end through contract attachments, or require the caller to name it

   - files: @api/Python-Service/app/projects/frontend/live_setup.py @api/Python-Service/app/tests/test_live_setup.py
   - covers: live-screens-setup-patch#1-3, live-screens-setup-patch#F2
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_live_setup.py -k serving_backend` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_live_setup.py -k serving_backend` @ 21f28b1

2. [x] T2 Build Angular front-end changes: screen-names file, main.ts hook, index.html tag, proxy

   - files: @api/Python-Service/app/projects/frontend/live_setup.py @api/Python-Service/app/tests/test_live_setup.py
   - covers: live-screens-setup-patch#4-6, live-screens-setup-patch#10, live-screens-setup-patch#F1
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_live_setup.py -k frontend_changes` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_live_setup.py -k frontend_changes` @ 38ca78d

3. [x] T3 Build PHP back-end changes: package requirement, framework hook, .env.example lines, finishing commands

   - files: @api/Python-Service/app/projects/frontend/live_setup.py @api/Python-Service/app/tests/test_live_setup.py
   - covers: live-screens-setup-patch#7-9
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_live_setup.py -k backend_changes` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_live_setup.py -k backend_changes` @ 84a4729

4. [x] T4 Serve the changes as JSON and per-repository patches, front end only without back-end access

   - files: @api/Python-Service/app/routers/frontend.py @web/src/server/frontendRoutes.ts @web/tests/liveSetupPatch.test.ts
   - covers: live-screens-setup-patch#11
   - done when: `cd web && npx tsx --test tests/liveSetupPatch.test.ts` passes
   - proof: `cd web && npx tsx --test tests/liveSetupPatch.test.ts` @ 56b5c49

5. [x] T5 Offer patch downloads, the git apply command and a back-end picker in the Live tab

   - files: @web/src/components/LiveSetup.vue @web/src/components/UiMapView.vue @web/src/utils/liveSetup.ts @web/tests/liveSetupDownloads.test.ts
   - covers: live-screens-setup-patch#9
   - done when: `cd web && npx tsx --test tests/liveSetupDownloads.test.ts` passes (a new file, so the check fails before the change)
   - proof: `cd web && npx tsx --test tests/liveSetupDownloads.test.ts` @ 59325a3

### Phase 2: Vue, React and SvelteKit front ends

Expanded 2026-12-09 at 59325a3, after Phase 1 was proven. Each framework keeps Phase 1's shape: one new screen-names file and one hook line.

6. [x] T6 Build Vue Router changes: screen-names file and one hook after app.use(router)

   - files: @api/Python-Service/app/projects/frontend/live_setup.py @api/Python-Service/app/tests/test_live_setup.py
   - covers: live-screens-setup-patch#4-5, live-screens-setup-patch#10
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_live_setup.py -k vue_changes` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_live_setup.py -k vue_changes` @ 9a0dd7d

7. [x] T7 Build React Router changes: screen-names file and one hook after createBrowserRouter

   - files: @api/Python-Service/app/projects/frontend/live_setup.py @api/Python-Service/app/tests/test_live_setup.py
   - covers: live-screens-setup-patch#4-5, live-screens-setup-patch#10, live-screens-setup-patch#F1
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_live_setup.py -k react_changes` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_live_setup.py -k react_changes` @ 6f40b6b

8. [x] T8 Build SvelteKit changes: afterNavigate in the root layout and the app.html tag

   - files: @api/Python-Service/app/projects/frontend/live_setup.py @api/Python-Service/app/tests/test_live_setup.py
   - covers: live-screens-setup-patch#4-5, live-screens-setup-patch#10
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_live_setup.py -k svelte_changes` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_live_setup.py -k svelte_changes` @ 6fbffce

9. [x] T9 Add the /_indexer proxy to Vite dev servers

   - files: @api/Python-Service/app/projects/frontend/live_setup.py @api/Python-Service/app/tests/test_live_setup.py
   - covers: live-screens-setup-patch#6
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_live_setup.py -k vite_proxy` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_live_setup.py -k vite_proxy` @ 895a47d

### Phase 3: Coding agents

Expanded 2026-12-09 at 895a47d, after Phase 2 was proven. The agent works in the developer's checkout, so it applies the diffs, runs the commands and writes the local `.env` lines itself, then confirms with the setup check.

10. [x] T10 Expose the setup changes and the setup status to IDE tokens

   - files: @web/src/server/ideRoutes.ts @web/src/server/liveSetupAccess.ts @web/src/server/frontendRoutes.ts @web/tests/ideLiveSetupRoutes.test.ts
   - covers: live-screens-setup-patch#11
   - done when: `cd web && npx tsx --test tests/ideLiveSetupRoutes.test.ts` passes (a new file, so the check fails before the change)
   - proof: `cd web && npx tsx --test tests/ideLiveSetupRoutes.test.ts` @ 414ea87

11. [x] T11 Add the MCP tool setup_live_screens with diffs, commands, .env lines and next check

   - files: @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py
   - covers: live-screens-setup-patch#12
   - done when: `cd ide/mcp && python3 -m unittest test_dia_mcp.SetupLiveScreensTest` passes
   - proof: `cd ide/mcp && python3 -m unittest test_dia_mcp.SetupLiveScreensTest` @ 7c0545f

12. [x] T12 Add the MCP tool get_live_screens_status reporting which setup step is missing

   - files: @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py @ide/mcp/README.md
   - covers: live-screens-setup-patch#12
   - done when: `cd ide/mcp && python3 -m unittest test_dia_mcp.LiveScreensStatusTest` passes
   - proof: `cd ide/mcp && python3 -m unittest test_dia_mcp.LiveScreensStatusTest` @ 85184d6

### Phase 4: Apply on this computer

Expanded 2026-12-09 at 85184d6, after Phase 3 was proven. The desktop helper (`api/telemetry-dev/runtime_setup.py helper`, started by `just up`) already plans and applies Compose edits behind an origin-bound token and a native approval dialog; front-end setup reuses that token, the approval dialog and the single-use plan.

13. [x] T13 Plan a setup patch against a checkout folder the developer names, without changing it

   - files: @api/telemetry-dev/live_setup_local.py @api/telemetry-dev/runtime_setup.py @api/telemetry-dev/test_runtime_setup_flows.py @justfile
   - covers: live-screens-setup-patch#13
   - done when: `cd api/telemetry-dev && python3 -m unittest test_runtime_setup_flows.LiveSetupApplyTest.test_plan_reads_the_named_checkout` passes
   - proof: `cd api/telemetry-dev && python3 -m unittest test_runtime_setup_flows.LiveSetupApplyTest.test_plan_reads_the_named_checkout` @ 40b1fd6

14. [x] T14 Apply a planned patch after the desktop approval, refusing when files changed since

   - files: @api/telemetry-dev/live_setup_local.py @api/telemetry-dev/runtime_setup.py @api/telemetry-dev/test_runtime_setup_flows.py
   - covers: live-screens-setup-patch#14, live-screens-setup-patch#F3
   - done when: `cd api/telemetry-dev && python3 -m unittest test_runtime_setup_flows.LiveSetupApplyTest` passes
   - proof: `cd api/telemetry-dev && python3 -m unittest test_runtime_setup_flows.LiveSetupApplyTest` @ 89b54d4

15. [x] T15 Offer "Apply on this computer" in the Live tab when the helper is running

   - files: @web/src/components/LiveSetup.vue @web/src/utils/liveSetup.ts @web/tests/liveSetupLocal.test.ts
   - covers: live-screens-setup-patch#13-14
   - done when: `cd web && npx tsx --test tests/liveSetupLocal.test.ts` passes (a new file, so the check fails before the change)
   - proof: `cd web && npx tsx --test tests/liveSetupLocal.test.ts` @ 0a7effe

## Waiting on

- A provider attachment of skiplanner's API contract, so its back end is found without asking (owner: the skiplanner project administrators).
- Token-only sign-in support in the relay, which accepts views only with the back end's session cookie (owner: the developer-assistant-otel package maintainers).

## Acceptance Criteria

- Every task is checked with a proof commit.
- On skiplanner-web, the front-end patch applies with `git apply` to its indexed commit, and the back-end patch to skiplanner's.
- The Live tab offers the downloads for skiplanner-web, with skiplanner chosen in the back-end picker.

## Dependencies

- @.archcore/frontend-assist/live-screens-setup-patch.spec.md
- @.archcore/runtime-telemetry/runtime-setup-in-browser-with-desktop-approval.adr.md

## Declared Delta

- add: the setup-patch capability, owned by `live-screens-setup-patch.spec.md`.
- add: MCP tool `setup_live_screens`, owned by the same spec.
- add: desktop helper plan and apply endpoints for front-end setup, under the runtime-setup approval ADR.