---
title: "Impact Checks the Live and the Newest Front End"
status: draft
tags:
  - "api"
  - "frontend"
  - "regression"
---

## Context

The two repositories are released at different times. If the newest front end no longer calls a route but the live one does, checking only the newest code says that removing the route is safe, and users get a broken page.

## Decision

An impact check reads two revisions of each front end:

- **Newest**: the newest indexed commit.
- **Live**: what an operator named as live. A monitored environment comes first. The newest indexed commit of the live branch stands in when that environment reports nothing.

Callers in the live code break users now. Callers only in the newest code break at the next release. When live is unknown, the result says so with the reason and is never presented as live.

A running copy is not taken as live on its own: a developer's machine or a test server also reports to Runtime monitoring, so an operator names the environment.

## Alternatives

- **Newest only.** Simple, and wrong in the case above.
- **Record every deployment.** Exact, but needs a CI step in every repository.
- **Take any single running commit as live.** Needs no setup, but may be a test server.

## Consequences

- A live branch is an assumption. If it is merged but not deployed, DIA is ahead of reality, so the screen names how live was chosen.
- Revision cleanup keeps the live revision of linked projects.
- The first check of a new revision reads the front end twice.
