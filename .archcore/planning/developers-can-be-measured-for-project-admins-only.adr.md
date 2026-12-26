---
title: "DIA Can Measure Individual Developers, for Project Admins Only, in a Separate Module"
status: draft
tags:
  - "component:developer-measures"
  - "component:planning"
  - "security"
---

## Context

Until now DIA measured projects and tasks, never people. "Measuring individual developer performance" is a non-goal of @.archcore/check-in-calendar/developer-check-in-calendar.prd.md, and decision 5 of @.archcore/check-in-calendar/improvement-plan-priority-is-computed-and-tasks-close-on-evidence.adr.md keeps metrics at project and task level.

On 2026-12-26 the user asked for two things that need figures per person: velocity, to suggest who takes a Jira task, and measures of how each developer's roadmap work turned out. For the measures the user chose a page for admins only that compares people, over the narrower options offered.

These measures are weak evidence. The commit that last changed a line is often not the cause of a bug, rework includes healthy refactoring, and review comments grow with the size of a merge request. Measuring people can also require notice or staff agreement by law.

## Decision

1. **Velocity** belongs to `planning`. It is a range per person, from story points or else finished issues and cycle time. An operator sees it only inside an assignment suggestion, and each person sees their own. It is computed on request and not stored.
2. **Developer measures** belong to `developer-measures`: roadmap participation, tasks succeeded or failed, rework, confirmed bugs, and review comments on merge requests. A task failed when it was rejected, reopened after done, or sent back from review or test.
3. Only admins of that project and global admins can read the measures. The web server and the API both check it, and the answer to anyone else does not reveal whether figures exist.
4. Both are off by default, with separate switches for a project admin. While measures are on, every member sees a notice that says what is measured and shows no figures.
5. There is no combined score. Every figure opens the tasks or commits behind it, and an admin can exclude an item with a reason.
6. A bug counts only after an admin confirms the source commit that DIA suggested.
7. Measures never affect assignment or next-task suggestions. Names, velocity and measures never go to a model, to MCP or into an export.
8. Measure facts are deleted after 180 days, or when the person leaves the team list. Every view of the page is logged.

This is an exception for these two modules. The non-goal and decision 5 stay in force for Check-ins and the roadmap board.

## Alternatives Considered

- **Team figures only.** Not chosen by the user: it does not show how each person's work turned out.
- **Each developer sees their own measures.** Offered and not chosen. Its loss is recorded under Consequences.
- **One score per developer.** Rejected: it hides how differently reliable the measures are.
- **Count suggested bug sources without confirmation.** Rejected: the suggestion is often wrong.

## Consequences

- Developers cannot see or dispute their own figures in DIA. Only admins can correct an item, so a wrong attribution can stay unnoticed.
- The person who turns the measures on is responsible for notice and staff agreement. DIA shows the notice, but cannot check the law.
- People may work toward the figures, for example with smaller tasks or fewer review comments.
- Tests have to prove that no other route, prompt, export or MCP tool returns a person's figures.
