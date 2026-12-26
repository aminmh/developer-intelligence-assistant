---
title: "Planning and Developer Measures Are Two Modules, and Planning Ranks in Code"
status: draft
tags:
  - "component:planning"
  - "modules"
---

## Context

The improvement plan of Check-ins ranks problems DIA has detected (@.archcore/check-in-calendar/check-in-improvement-plan.spec.md). It does not know the team's goals, roadmap, requests, deadlines, capacity or tickets, so it cannot answer what the team should do next or who should take it.

The user asked on 2026-12-26 for a Planning section that takes a roadmap file or Jira link and people's input, reads Jira and GitLab, and recommends what to do next for one project. The same request includes measures of individual developers. Not every install that wants planning wants to measure people.

DIA is one codebase with optional modules listed in @api/Python-Service/app/config/modules.yml (@.archcore/modules/one-codebase-optional-modules-over-shared-core.adr.md).

## Decision

1. Planning is its own module, `planning`, with audience `both`. It requires no other module. It reads Check-ins, Handoff, and UI map and API contracts only through `uses`, and names the part that is off when one of them does not run.
2. Developer measures are a second module, `developer-measures`, that requires `planning`. Its audience is `team` and `bundled` is false, so only its name or `all` selects it.
3. Priority is computed in code from goals served, dates, Jira priority, evidence score and size. Every ranked row shows these parts. The same inputs give the same order.
4. The external model explains, and suggests goal links and duplicates. It cites only ids it was given, never changes the order, and a suggested goal link counts only after an operator confirms it.
5. Sending planning data to the external model needs its own project consent, off by default. The consent for source code does not cover it. Import and ranking work without it.
6. Code that Planning shares with other modules (token encryption, the remote model call, the commit reader) moves into the core. The core imports neither module.

## Alternatives Considered

- **Extend the improvement plan in Check-ins.** Rejected: its tasks close on evidence that a problem is gone, which does not fit roadmap items, and Planning would need Check-ins to be on.
- **One module for both.** Rejected: turning on Planning would also install the measuring of people.
- **Let the model rank.** Rejected: the order would change between runs and could not be explained part by part. This follows @.archcore/check-in-calendar/improvement-plan-priority-is-computed-and-tasks-close-on-evidence.adr.md.
- **Reuse the source-code consent.** Rejected: roadmaps and tickets can hold customer data that nobody agreed to send.

## Consequences

- An install with `DIA_MODULES` unset runs every module, so both appear after an upgrade. Velocity, measures and the model consent still start switched off.
- Two plans exist side by side: the improvement plan for detected problems, and Planning, which takes the improvement plan's evidence as one of its inputs.
- Moving shared code into the core changes imports in Check-ins and Handoff.
