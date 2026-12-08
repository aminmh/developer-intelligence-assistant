---
title: "Roadmap Progress Is Set by Developers and Verified by Evidence"
status: draft
tags:
  - "component:check-ins"
---

## Context

The improvement plan closes a task only when its evidence resolves (@.archcore/check-in-calendar/improvement-plan-priority-is-computed-and-tasks-close-on-evidence.adr.md, decision 2). On the first real project that made the plan hard to work from: developers could not show that they had started or finished something, a fix waiting for the 72-hour Sentry quiet window looked like no progress, and each regenerated version started over. The user asked (2026-12-08) for a roadmap developers can track themselves, as a Kanban board, with the evidence checking their claims rather than setting their progress.

## Decision

1. "Save as roadmap" copies the current plan's tasks onto one board per project as cards in To do, In progress and Done, with each task's steps as a checklist.
2. Developers move cards and tick steps; the evidence never moves a card.
3. The evidence check labels cards instead: a done card is **verified** when every item it cites is resolved, accepted or dismissed, and **still seen** when one is not; a card not yet done whose items are all closed **looks fixed**.
4. Saving a newer plan adds cards only for task lineages the board does not hold; cards already there keep their column and ticked steps.
5. The plan itself keeps closing tasks only on evidence (unchanged); its view stops offering status moves, because tracking happens on the roadmap.
6. Roadmap progress is project-level (cards and steps done), never a per-person measure.

## Alternatives

- **Keep evidence-only progress.** Honest, but developers see no progress for days and cannot plan their week on it.
- **Fully manual progress.** Simple, but a card marked done while Sentry still records the error looks finished.
- **Track progress on plan tasks directly.** Every regeneration replaces the tasks, so progress would be lost or need carry-over rules on each version.

## Consequences

- Two signals sit side by side: what developers say (column, ticked steps) and what the evidence says (verified, still seen, looks fixed). A disagreement is visible, not resolved automatically.
- The roadmap keeps its own copy of the evidence it cites and rechecks it at most every 15 minutes.
- Removing a card is an operator action; it does not change the plan.
