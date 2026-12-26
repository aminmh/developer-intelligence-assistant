---
title: "Planning: What to Do Next, Who Takes It, and the Next Task After a Merge"
status: draft
tags:
  - "component:planning"
surface: behavior
---

## Purpose & Scope

Planning recommends what one project should do next, suggests who takes each task, and suggests a developer's next task after a merge. It follows @.archcore/planning/planning-is-two-modules-and-ranks-in-code.adr.md.

Excluded: developer measures (their own spec), Linear, GitLab issues, wikis, writing anything to Jira except the assignee, and plans across organizations.

## Surface

Everything here is planned; no file exists yet.

- `api/Python-Service/app/planning/`: store, imports, candidates, priority, recommendation, Jira, velocity, assignment, GitLab, next task.
- `planning.sqlite`: every table holds `project_id`.
- `web/src/server/planningRoutes.ts` and `PlanningView.vue`: panels Recommendation, Roadmap, Inputs, Assign, My next task, Decisions.
- @web/src/server/gitWebhookRoutes.ts: accepts GitLab merge request events.
- `ide/vscode/` and `ide/jetbrains/`: a notification that links to DIA.

| Role | May do |
|---|---|
| Member | Read, add requests, see own velocity, accept or skip own next task |
| Operator | Import, edit goals and capacity, generate, decide, assign, change or withdraw a next task |
| Project admin | Manage Jira, linked repositories, model consent and the velocity switch |

Roadmap inputs: `.xlsx`, `.csv`, `.docx`, `.md`, `.txt`, `.pdf` with selectable text, and links to a Jira board, filter, search, epic or release.

## Normative Behavior

Import
1. WHEN an operator uploads a roadmap, Planning MUST show the items it understood and save nothing before the operator confirms them.
2. WHEN an operator uploads a newer version, Planning MUST show added, changed and removed items before applying them.
3. WHEN Planning reads a file, it MUST parse it in a separate process with time and memory limits.
4. WHEN an import ends, Planning MUST delete the original file.
5. WHEN an operator pastes a Jira link, Planning MUST read it only if it points to the connected Jira.
6. WHEN the link names an Advanced Roadmaps plan, Planning MUST ask for the plan's CSV export or its boards or filters.

Ranking
7. WHEN candidates share a Jira key, Planning MUST count them as one.
8. WHEN Planning ranks candidates, it MUST compute the order in code and show each part of the score.
9. WHEN the inputs are unchanged, Planning MUST return the same order.
10. WHEN the model answers, Planning MUST drop every id it was not given.
11. WHEN the model suggests a goal link, Planning MUST leave it out of the score until an operator confirms it.
12. WHILE the project's planning consent is off, Planning MUST send nothing to the external model and MUST still rank.
13. WHEN an operator accepts, reorders or rejects a row, Planning MUST record who, why and on which inputs.

Jira
14. WHEN Planning syncs Jira, it MUST leave out issues that have a security level.
15. WHEN Planning stores an issue, it MUST NOT store its description or comments.
16. WHEN a stored issue row is older than 180 days, Planning MUST delete it.

Velocity and assignment
17. WHEN Planning computes velocity, it MUST use the board's last 6 closed sprints, or the last 12 weeks without sprints.
18. WHEN at least 80% of finished issues have points, Planning MUST use points; otherwise finished issues and cycle time.
19. WHEN fewer than 3 periods hold data, Planning MUST answer "not enough data".
20. WHEN someone who is not an operator asks for another person's velocity, Planning MUST refuse.
21. WHEN Planning writes an assignee, it MUST have an operator's confirmation, or the acceptance of the person the task was suggested to.
22. WHEN Planning is about to write an assignee, it MUST re-read the issue and skip it if the assignee changed.

Next task
23. WHEN a merge request is merged, Planning MUST suggest one task and at most two alternatives to its author.
24. WHEN Planning suggests a task, the task MUST be ready, unassigned, not blocked and in the person's area.
25. WHEN several tasks qualify, Planning MUST order them by roadmap priority before epic, code or newly unblocked work.
26. WHEN Planning suggests a task, it MUST hold it for that person for 24 hours.
27. WHEN a merge event arrives, Planning MUST read the merge request from GitLab instead of trusting the event.
28. WHEN the same merge is reported twice, Planning MUST keep one suggestion.
29. WHEN someone accepts a suggestion made to another person, Planning MUST refuse.

## Constraints & Invariants

- No prompt, MCP answer or export holds a person's name, velocity or measure.
- A skipped suggestion and its reason are never a measure.
- Planning works with every other optional module off, and names the source that is off.
- Tokens never appear in an answer, a log or the browser.
- Every reason shown for a suggestion is written by code.

## Failure Behavior

- F1. IF a file is over 20 MB, over the unpacked limit, a macro file, an old Office format or a scan, THEN Planning MUST refuse it and say what to do.
- F2. IF Jira or GitLab cannot be read, THEN Planning MUST show the last sync time and the reason, and keep the stored rows.
- F3. IF one assignment fails, THEN Planning MUST report it on its row and continue with the others.
- F4. IF the model call fails, THEN Planning MUST show the ranking without written reasons and say so.
- F5. IF the author of a merge request matches nobody on the team list, THEN Planning MUST list the merge for an operator.
- F6. IF Planning stops during an import or run, THEN it MUST close that work as interrupted at the next start.

## Conformance

Planned tests in `api/Python-Service/app/tests/`, run with `python -m pytest tests/<file>`; none exists yet:

- 1–4, F1, F6: `test_planning_imports.py`
- 5–6, 14–16, F2: `test_planning_jira.py`
- 7–13, F4: `test_planning_ranking.py`
- 17–22, F3: `test_planning_assignment.py`
- 23–29, F5: `test_planning_next_task.py`
- Roles, module off, merge events: `web/tests/planningRoutes.test.ts`

Example: Given a back-end merge that adds an endpoint and a front-end task blocked by it, When each developer merges, Then the back-end developer gets the next back-end task and the front-end developer gets the unblocked screen.
