---
title: "Implement Public Server Mode, Planning and Developer Measures"
status: draft
tags:
  - "component:planning"
  - "installation"
  - "modules"
---

## Goal

Ship Planning on a public server: a ranked list of what to do next from the roadmap, Jira and DIA's evidence, assignment suggestions, a next task after each merge, and admin-only developer measures. One pull request per phase. Approved by the user on 2026-12-26.

## Tasks

### Phase 1: Public server mode

- [x] T1 Move the encryption out of `telemetry/webhook_secrets.py` into `infra/app_secrets.py` and add the connector token store. proof: `python -m pytest app/tests/test_app_secrets.py` @ 64713c44
- [x] T2 Save and read the Git source token through the API in server mode. proof: `npx tsx --test tests/serverMode.test.ts` @ 64713c44
- [x] T3 Check secrets and addresses when the API and the web server start in server mode. proof: `python -m pytest app/tests/test_server_mode.py` @ 64713c44
- [x] T4 Limit whole-server settings to global admins in server mode. proof: `npx tsx --test tests/serverMode.test.ts` @ 64713c44
- [x] T5 Add the server mode to the installer: public proxy, certificates, closed ports, preflight and verification. proof: `python3 -m unittest test_server_mode` in `tests/installer` @ 64713c44
- [ ] T6 Write the setup, backup and restore guide. Written in @docs/server-installation.md; close it once its backup and restore steps have been tried in T7.
- [ ] T7 Install on a test server and scan it from outside.

### Phase 2: Planning with roadmap files

- [x] T8 Add the `planning` module, its store and its pages. proof: `python -m pytest app/tests/test_planning_http.py app/tests/test_modules_registry.py` and `npx tsx --test tests/planningRoutes.test.ts tests/planningView.test.ts` in `web` @ 112222f6
- [x] T9 Read roadmap files in a limited process, with review before saving. proof: `python -m pytest app/tests/test_planning_imports.py` @ 112222f6
- [x] T10 Add goals, requests, capacity, ranking, the model's reasons and the decision record. proof: `python -m pytest app/tests/test_planning_ranking.py` @ 112222f6

### Phase 3: Jira and roadmap links

- [ ] T11 Probe the user's Jira read-only for each call the client needs.
- [ ] T12 Add the connection, links and sync.

### Phase 4: Velocity and assignment

- [ ] T13 Add the team list, velocity, capacity and suggestions.
- [ ] T14 Write confirmed assignees to Jira.

### Phase 5: Next task from GitLab merges

- [ ] T15 Accept merge request events and link several repositories to one plan.
- [ ] T16 Suggest, hold, accept and skip the next task.
- [ ] T17 Show the suggestion in both editor plugins.

### Phase 6: Developer measures

- [ ] T18 Write the spec of `developer-measures` with the user's Jira statuses.
- [ ] T19 Add the module, its facts, bug review and the admin page.

## Acceptance Criteria

- Each clause of @.archcore/planning/planning.spec.md and @.archcore/installation/public-server-mode.spec.md has a passing test.
- With `APP_DEPLOYMENT_MODE` unset, local installs behave as before.
- `DIA_MODULES=planning` starts and works alone.
- No route, prompt, export or MCP answer returns a person's figures to anyone the ADR does not name.

## Dependencies

- Phase 1: the server's operating system, size and domain, and how the team signs in.
- Phase 2: one real roadmap file without sensitive parts.
- Phase 3: the Jira address and version, and a token entered in DIA's own form.
- Phase 5: the GitLab address and repositories, and whether branches or titles carry the Jira key.
- Phase 6: which Jira statuses mean rejected, review and test, and confirmation that the team may be measured.
