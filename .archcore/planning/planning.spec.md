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

Exists:

- @api/Python-Service/app/planning/: store, imports, candidates, priority, recommendation, endpoints under `/planning/projects/{project_id}`.
- `planning.sqlite`: every table holds `project_id`.
- @web/src/server/planningRoutes.ts and @web/src/components/PlanningView.vue: panels Recommendation, Roadmap, Inputs, Decisions.
- @api/Python-Service/app/planning/jira/: connection, client, links and sync. @api/Python-Service/app/infra/public_https.py makes every outbound request.
- @web/src/server/oidcAuth.ts: a viewer may add a request and say who they are in Jira, and write nothing else.
- @api/Python-Service/app/planning/team.py, @api/Python-Service/app/planning/velocity.py, @api/Python-Service/app/planning/assignment.py and the panels Assign and My work.

- @api/Python-Service/app/planning/gitlab.py, @api/Python-Service/app/planning/next_task.py and @api/Python-Service/app/planning/merge_http.py: linked GitLab repositories, merges and next tasks. GitHub is not supported.
- GitLab merge request events in @web/src/server/gitWebhookRoutes.ts, and a check of every linked repository each 10 minutes.
- `GET /api/ide/next-tasks` in @web/src/server/ideRoutes.ts, for personal tokens; @ide/vscode/src/nextTasks.ts and @ide/jetbrains/src/main/kotlin/core/NextTasks.kt tell the developer and link to My work.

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
4. WHEN Planning reads an uploaded file, it MUST keep the file in memory only and never store it.
5. WHEN an operator pastes a Jira link, Planning MUST read it only if it points to the connected Jira.
6. WHEN the link names an Advanced Roadmaps plan, Planning MUST ask for the plan's CSV export or its boards or filters.

Ranking
7. WHEN candidates share a Jira key, Planning MUST count them as one.
8. WHEN Planning ranks candidates, it MUST compute the order in code and show each part of the score.
9. WHEN the inputs are unchanged, Planning MUST return the same order.
10. WHEN the model answers, Planning MUST drop every id it was not given.
11. WHEN the model suggests a goal link or a duplicate, Planning MUST leave it out of the ranking until an operator confirms it.
12. WHILE the project's planning consent is off, Planning MUST send nothing to the external model and MUST still rank.
13. WHEN an operator accepts, reorders or rejects a row, Planning MUST record who, why and on which inputs.

Jira
14. WHEN Planning syncs Jira, it MUST leave out issues that have a security level.
15. WHEN Planning stores an issue, it MUST NOT store its description or comments.
16. WHEN an issue was finished more than 180 days ago, or left every link, Planning MUST delete its row at the next sync that finds this.

Velocity and assignment
17. WHEN Planning computes velocity, it MUST use the last 6 closed sprints of the newest board, or the last 12 weeks when fewer than 3 sprints closed.
18. WHEN at least 80% of finished issues have points, Planning MUST use points; otherwise finished issues and cycle time.
19. WHEN fewer than 3 periods hold data, Planning MUST answer "not enough data".
20. WHEN someone who is not an operator asks for another person's velocity, Planning MUST refuse.
21. WHEN Planning writes an assignee, it MUST have an operator's confirmation, or the acceptance of the person the task was suggested to.
22. WHEN Planning is about to write an assignee, it MUST re-read the issue and skip it if the assignee changed.

Next task
23. WHEN a merge request is merged, Planning MUST suggest one task and at most two alternatives to its author.
24. WHEN Planning suggests a task, the task MUST be ready, unassigned, not blocked and in the person's area. A task of unknown area qualifies only when nothing in the area does.
25. WHEN several tasks qualify, Planning MUST order them by roadmap priority before newly unblocked work, epic or component. Priority is similar within 10 points of the best row.
26. WHEN Planning suggests a task, it MUST hold it for that person for 24 hours.
27. WHEN a merge event arrives, Planning MUST read the merge request from GitLab instead of trusting the event.
28. WHEN the same merge is reported twice, Planning MUST keep one suggestion.
29. WHEN someone accepts a suggestion made to another person, Planning MUST refuse.

## Constraints & Invariants

- No prompt, MCP answer or export holds a person's velocity or measure, an e-mail address, or a name from the owner and capacity fields. A name that Planning doesn't know can stay in free text, and the consent switch says so.
- A skipped suggestion and its reason are never a measure. The task is not suggested to that person again for 30 days.
- A blocker counts as cleared when Jira says it is done or a merged merge request names it. Only Jira's "blocks" links are read, not API contracts.
- A merge from a long-lived branch such as develop or a release leads to no suggestion.
- A merge's author is matched by the GitLab user name an operator set, the Jira user name, the full name or a commit address; more than one match counts as none.
- Linking another DIA project's repository needs an admin of both projects.
- Velocity credits the assignee at the last move to a finished status. Epics, issues that are open again, and finished statuses named like rejected, cancelled or duplicate count for nobody.
- A person is linked to an account by an operator, or by an e-mail address that the sign-in provider verified. A member's own claim or a typed address opens nothing.
- Only assignment suggestions and a person's own page hold a velocity, and only while a project admin has it switched on.
- Planning works with every other optional module off, and names the source that is off.
- Tokens never appear in an answer, a log or the browser. A token is encrypted for one project and one address, so a changed address needs the token again.
- Every Jira query is limited to the Jira projects that an admin named. Members of the DIA project see all issues of these projects that the shared account can read and that have no security level.
- Outbound requests use HTTPS, follow no redirect and connect to the address that was checked. Private addresses need `PLANNING_ALLOW_PRIVATE_HOSTS=1`; loopback and link-local addresses are always refused.
- A refused token stops the timed sync until someone saves the connection or starts a sync, because repeated failures can lock the shared account.
- Every reason shown for an assignment or next-task suggestion is written by code. Reasons in the ranked list that the model wrote are marked as AI.
- A move applies to the list it was made on. A new list starts from the computed order.

## Failure Behavior

- F1. IF a file is over 20 MB, over the unpacked limit, a macro file, an old Office format or a scan, THEN Planning MUST refuse it and say what to do.
- F2. IF Jira or GitLab cannot be read, THEN Planning MUST show the last sync time and the reason, and keep the stored rows.
- F3. IF one assignment fails, THEN Planning MUST report it on its row and continue with the others.
- F4. IF the model call fails, THEN Planning MUST show the ranking without written reasons and say so.
- F5. IF the author of a merge request matches nobody on the team list, THEN Planning MUST list the merge for an operator.
- F6. IF Planning stops during an import or run, THEN it MUST close a run as interrupted at the next start. An import holds no stored state, so nothing is left to close.

## Conformance

Tests in `api/Python-Service/app/tests/`, run with `python -m pytest tests/<file>`:

- 1–4, F1: @api/Python-Service/app/tests/test_planning_imports.py
- 5–6, 14–16, F2: @api/Python-Service/app/tests/test_planning_jira.py
- 7–13, F4: @api/Python-Service/app/tests/test_planning_ranking.py
- 17–22, F3: @api/Python-Service/app/tests/test_planning_assignment.py
- 23–29, F5: @api/Python-Service/app/tests/test_planning_next_task.py; the event: @web/tests/gitWebhookRoutes.test.ts
- Editor plugins: @web/tests/ideNextTaskRoutes.test.ts and the cases in `ide/shared/cases/next_tasks.json`, run by both plugins
- Endpoints, consent, F6: @api/Python-Service/app/tests/test_planning_http.py
- Roles: @web/tests/planningRoutes.test.ts and @web/tests/serverMode.test.ts (the sign-in guard)
- Page: @web/tests/planningView.test.ts

Example: Given a back-end merge that adds an endpoint and a front-end task blocked by it, When each developer merges, Then the back-end developer gets the next back-end task and the front-end developer gets the unblocked screen.
