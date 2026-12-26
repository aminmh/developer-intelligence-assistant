---
title: "Developer Measures: How Each Developer's Roadmap Work Turned Out, for Project Admins Only"
status: draft
tags:
  - "component:developer-measures"
  - "component:planning"
  - "security"
surface: behavior
---

## Purpose & Scope

Developer measures shows the admins of a project how each developer's work on the plan turned out: work finished, tasks that succeeded or failed, rework, review comments and confirmed bugs. It follows @.archcore/planning/developers-can-be-measured-for-project-admins-only.adr.md.

Excluded: a combined score, measures for anyone but project and global admins, velocity (@.archcore/planning/planning.spec.md), GitHub reviews, and any use of a figure to assign work.

## Surface

- @api/Python-Service/app/developer_measures/: store, outcomes, rework, bug sources, review counts, report, the collecting round, endpoints under `/developer-measures/projects/{project_id}`.
- `measures.sqlite`: every table holds `project_id`. Figures are computed on request and not stored.
- @web/src/server/developerMeasuresRoutes.ts, and the tab Measures of @web/src/components/PlanningView.vue in @web/src/components/planning/PlanMeasures.vue.
- Read from Planning: the team list, Jira status history, linked GitLab repositories. Read from Handoff while it is on: which commits were made with a coding agent.

| Measure | What counts |
|---|---|
| Work on the plan | Finished tasks and their points; commits that name a task |
| Task results | One result per task: failed (rejected, reopened after done, sent back from review or test), else succeeded once done |
| Rework | Share of a developer's added lines that they changed again within 30 days |
| Review comments | Comments of others on their merged merge requests, with threads, merge requests and changed lines; comments given |
| Bugs | Fixed bugs that an admin traced to one of their commits |

## Normative Behavior

Switch and access
1. WHILE a project's switch is off, Developer measures MUST collect nothing and show no figure. The switch is off at first.
2. WHEN a project admin saves the statuses that mean review, test or rejected, Developer measures MUST refuse a status that means both.
3. WHEN anyone but an admin of that project or a global admin asks for a figure, the web server and the API MUST each answer 404 with the same text.
4. WHILE the switch is on, Developer measures MUST tell every member of the project what is measured, without a figure.

Task results
5. WHEN a task was rejected, reopened or sent back in the period, Developer measures MUST count it as failed once, by its first such event.
6. WHEN a task counts, Developer measures MUST credit the person it was assigned to at that moment.
7. WHEN a person has fewer than 5 task results, Developer measures MUST answer "too little data" and no figure.

Rework
8. WHEN Developer measures reads a commit, it MUST leave out changed white space, moved lines, generated files, files that are not source code and merges.
9. WHEN a commit changes more than 3,000 lines of source code or 100 files, Developer measures MUST count none of its lines.
10. WHEN the origin of a line lies before the stored history, Developer measures MUST credit nobody.

Bugs
11. WHEN a bug is fixed, Developer measures MUST list the commits whose lines the fix changed, as suggestions.
12. WHILE no admin has confirmed a source commit, Developer measures MUST NOT count the bug for anyone.
13. WHEN an admin confirms, rejects or reopens a source, Developer measures MUST record who and when.

Review comments
14. WHEN Developer measures counts comments, it MUST leave out those of the author, of bots and of GitLab itself.
15. WHEN Developer measures reads a comment, it MUST NOT store its text.

Keeping and correcting
16. WHEN a fact is older than 180 days, Developer measures MUST delete it, also while the switch is off. While the module is off, this happens when the API starts.
17. WHEN a person leaves the team list, Developer measures MUST delete every fact about them before the next answer.
18. WHEN an admin leaves an item out, Developer measures MUST keep it visible with the reason and count it no longer.
19. WHEN an admin opens the comparison or a person, Developer measures MUST log who looked at what and when.

## Constraints & Invariants

- There is no combined score, and people are listed by name.
- Nothing outside the package imports it or opens its database, so no figure reaches a prompt, an MCP tool, an export, an assignment or a next-task suggestion.
- A commit author is matched by an address or full name on the team list, or by an admin's choice. More than one match counts as none. An admin's choice also moves that address's older commits.
- A round that is switched off while it runs stores nothing more. Deleting the facts waits until it has stopped.
- Code history exists only for DIA projects with a Git source. A repository linked by address counts for review comments only, and the page says so.
- Each merge request is counted once, when DIA first sees it merged. Later comments don't count.
- Commits of others are stored only when they name a Jira issue, without their author.
- DIA holds the last 500 commits of a revision, so coverage grows over time. The page names the first day it covers.
- The history is untrusted: Git runs without the repository's drivers, with limits on time and output.

## Failure Behavior

- F1. IF a source cannot be read, THEN Developer measures MUST show its reason, keep what it read before and continue with the others.
- F2. IF Handoff is off, THEN Developer measures MUST leave commits by coding agents unmarked instead of counting them as made by hand.
- F3. IF Git cannot show one commit, THEN Developer measures MUST count none of its lines and continue.

## Conformance

- 1–19, F1, F3: @api/Python-Service/app/tests/test_developer_measures.py
- 3, 4: @web/tests/developerMeasuresRoutes.test.ts and @web/tests/planningView.test.ts
- Texts and first setup: @web/tests/measuresView.test.ts

Example: Given Ann adds four lines on day 1 and replaces one of them on day 6, When Bob replaces another on day 13 to fix a bug, Then Ann's rework is one of five lines, and the bug counts for nobody until an admin confirms Ann's commit.
