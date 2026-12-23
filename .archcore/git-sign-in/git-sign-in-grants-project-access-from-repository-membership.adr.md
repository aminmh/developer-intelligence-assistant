---
title: "GitLab and GitHub Sign-in Grants Project Access from Repository Membership"
status: draft
tags:
  - "api"
  - "auth"
  - "frontend"
  - "security"
---

## Context

People signed in only through OIDC (@web/src/server/oidcAuth.ts), and an admin typed each OIDC subject and role into Project access. Developers already hold the right access in Git. Projects are already tied to repositories by their Git source (`GET /telemetry/git/sources`). An admin of any one project passes `isAdmin()` and can change `/config`. IDE, CI, event and feed tokens re-check access through `authRoleFor`.

The user chose on 2026-12-23: connected projects plus adding new ones, operator at most, and a recheck at sign-in with a 7-day limit.

## Decision

- The web server signs users in with GitLab or GitHub directly, beside OIDC. OIDC stays required; the bootstrap administrator still comes from it.
- Identity is `github:<id>` or `gitlab:<host>:<id>`, never merged with an OIDC account by email.
- Write access and above gives `operator`; read access gives `viewer`; `admin` is given by hand only.
- Access from Git is stored apart from hand-given roles, is checked at every sign-in and pauses 7 days after its last check. A hand-given role wins and does not expire.
- A Git source grants access only when a project admin, a global admin or the local development user configured it, or when it is the recorded repository of a project added from Git.
- The user's Git token stays in server memory for the session and is never written to disk.
- GitHub uses a GitHub App with read-only permissions, not an OAuth App.

## Alternatives

- **Broker GitLab and GitHub through Keycloak:** rejected; the app would not get the Git token that the membership check needs, and installations with another OIDC provider would lack the feature.
- **Make Git Maintainers project admins:** rejected; a project admin can change server-wide settings.
- **Hourly recheck:** rejected; it needs a stored refresh token per user.
- **Trust every Git source:** rejected; an operator could connect their own repository and let its members in.

## Consequences

- A developer removed in Git can keep access for up to 7 days, unless they sign in sooner.
- People who use only the IDE sign in on the web at least once a week.
- Someone with an OIDC account and a Git account has two separate accounts.
- Saved analyses and logs cover every project, so reading them now needs administrator access.
- A private project added from Git needs a saved access token to keep syncing after its creator signs out.
