---
title: "Improvement Plan Priority Is Computed and Its Tasks Close Only on Evidence"
status: draft
tags:
  - "component:check-ins"
---

## Context

Developers asked for an AI plan that turns everything the app collects about a project into prioritized work, and for a way to *see* that following it made the project better. A model that both ranks the work and decides when it is finished would grade its own homework: it could bury an urgent release blocker, or report progress nobody measured. The project already settled the same question for other AI output: AI-derived evidence is labelled and never decides an outcome (@.archcore/release/ai-derived-gate-evidence-needs-acceptance-and-never-blocks.adr.md), and only verification resolves a check-in (@.archcore/check-in-calendar/check-in-lifecycle.spec.md).

## Decision

1. Priority is code. Each evidence item gets a score from severity, recurrence, overdue days, user impact and release blocking (@api/Python-Service/app/checkins/plan_priority.py). Tasks fall in bands P0/P1/P2 from that score. The model groups items into tasks, writes the steps and may order tasks inside a band; it never moves a task to another band, and a P0 item it leaves out becomes a task of its own.
2. Only evidence closes a task. People move tasks between proposed, accepted, in progress and dropped. A task becomes done when every item it cites is resolved, accepted or dismissed at its source, and reopens when one comes back.
3. Improvement is measured, not claimed. A closed task's own metric is compared before the work and over an observation window after it (7 to 14 days); the project scorecard compares the evidence period with the same number of days ending now. An unknown side is shown as n/a or `not_measurable`, never as better.
4. The plan changes nothing else. It never moves a check-in, changes a severity or lifts a gate finding.
5. Metrics are project- and task-level only, never per developer (PRD non-goal: measuring individual performance).
6. Tasks carry a stable `lineage_id` across plan versions, and outside links (a Jira issue, later) attach to the lineage, so regenerating a plan never duplicates tickets. A later tracker sync exports only accepted or in-progress tasks on explicit action, treats a closed ticket as "awaiting evidence" rather than done, and never deletes an issue for a dropped task.

## Alternatives

- **Let the model rank and finish tasks.** Simplest, but unfalsifiable: nothing would show whether the project actually improved.
- **A checkbox per task.** Ticking boxes measures activity, not outcome, and lets dismissals look like fixes.
- **Turn every plan task into a check-in.** Reuses the lifecycle, but floods the calendar and the weekly noise budget with AI-made items.

## Consequences

- The plan is useful only where evidence sources are connected; a source with nothing in the period is reported as such, apart from a source that could not be read.
- Outcomes take a week or two to appear after a task closes.
- Dismissed evidence closes a task but is counted apart from fixes, so dismissing cannot inflate progress.
