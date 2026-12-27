---
title: "Linked Repositories Stay Two Projects"
status: draft
tags:
  - "api"
  - "auth"
  - "frontend"
---

## Context

A front end and its back end often live in two repositories. DIA indexes both but answered questions about one at a time. They could be merged into one project, or stay two projects with a link.

## Decision

They stay two projects. A link says that one consumes the other's API: a shared API contract, or a direct link stored on the front end. Impact and chat follow the link when a question needs it. Nothing is indexed again.

- Access is decided per project. The web server names only the projects the user can read.
- Consent to send source to the external model is decided per project.
- The first search of a chat covers the open project. The model reaches the other one through tools, by request method and path.

## Alternatives

- **One combined project.** One search over everything, but members of one repository would see the other, revisions of two repositories would need pairing, and equal names such as `Order` would mix.
- **A merged index beside the two projects.** Keeps access apart in theory, but doubles storage and needs a filter on every read.

## Consequences

- Cross-repository answers are computed on request and never stored in a report, because its readers may lack access to the other project.
- A paused answer resumes without linked projects, because access may have changed.
- A repository can link to several others, and old projects need no migration.
