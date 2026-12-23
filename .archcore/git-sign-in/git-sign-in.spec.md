---
title: "Git Sign-in and Projects Added from Git"
status: draft
tags:
  - "api"
  - "auth"
  - "frontend"
  - "security"
---

## Purpose & Scope

Covers sign-in with one GitLab host and github.com, the project access it grants, and adding a repository as a project. Not covered: linking accounts, GitHub Enterprise, several GitLab hosts, installations without OIDC.

## Surface

- Modules: @web/src/server/gitLogin.ts (provider client), @web/src/server/gitLoginRoutes.ts (routes), @web/src/server/oidcAuth.ts (store and roles), @web/src/components/GitProjectPicker.vue (adding a project).
- Routes: `GET /api/auth/providers`, `GET /api/auth/git/:provider/login`, `GET /api/auth/git/:provider/callback`, `GET /api/git-projects/repositories`, `POST /api/git-projects`.
- Auth store: `git_access` (`project_id`, `subject`, `role`, `repository`, `name`, `checked_at`), `git_projects` (`project_id`, `repository`, `private`, `created_by`).
- Settings: `GITLAB_LOGIN_URL`, `GITLAB_LOGIN_CLIENT_ID`, `GITLAB_LOGIN_CLIENT_SECRET`, `GITLAB_LOGIN_GROUPS`, `GITHUB_LOGIN_CLIENT_ID`, `GITHUB_LOGIN_CLIENT_SECRET`, `GITHUB_LOGIN_OWNERS`.

## Normative Behavior

1. WHEN sign-in starts, the web server MUST use state, PKCE S256 and a flow cookie bound to that provider.
2. WHEN a callback arrives, the web server MUST refuse it unless flow, state and provider match and the flow is unexpired.
3. WHEN a user signs in, the web server MUST check their membership in every trusted Git source on that provider's host.
4. WHEN a GitLab access level is 30 or higher, the web server MUST grant `operator`; from 20 to 29 it MUST grant `viewer`.
5. WHEN GitHub reports `push`, `maintain` or `admin`, the web server MUST grant `operator`; for `triage` it MUST grant `viewer`.
6. WHEN GitHub reports only `pull`, the web server MUST grant `viewer` on a private repository and nothing on a public one.
7. WHEN a source was configured by a subject who is not an administrator of the project, the web server MUST NOT trust it, except as the recorded repository in `git_projects`.
8. WHILE a user has a hand-given role on a project, the web server MUST use that role.
9. WHILE a `git_access` row was checked more than 7 days ago, the web server MUST NOT grant access from it.
10. The web server MUST include paused `git_access` rows in the membership list sent to the handoff service.
11. WHEN a user has no accessible project and no repository they may add, the web server MUST NOT start a session.
12. WHEN a project is added, the web server MUST re-check that the user has write access to the repository.
13. WHEN a project is added, the web server MUST refuse a project ID that any store already uses.
14. WHILE no owners or groups are configured for github.com or gitlab.com, the web server MUST refuse to add projects from it.
15. The web server MUST send a Git token only to its configured provider and to the Git source service.

## Constraints & Invariants

- The web server MUST NOT write a Git user token to disk or return one in a response.
- Access from Git is never `admin`.

## Failure Behavior

1. IF the provider reports that the user is not a member, THEN the web server MUST remove that `git_access` row.
2. IF a membership check times out or fails with a server error, THEN the web server MUST keep the row and its `checked_at` unchanged.
3. IF the list of used project IDs cannot be read, THEN the web server MUST refuse to add the project.
4. IF the session's Git token is gone, THEN the repository list MUST answer 409 with code `git_reconnect`.

## Conformance

Tests in @web/tests/gitLogin.test.ts and @web/tests/gitLoginRoutes.test.ts run the clauses against a fake provider.
