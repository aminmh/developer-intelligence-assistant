---
title: "Linked Repositories: Cross-Repository Impact and Chat"
status: draft
tags:
  - "agent-tools"
  - "api"
  - "frontend"
surface: behavior
---

## Purpose & Scope

A front-end project and a back-end project that are linked answer questions neither can answer alone: which screens a back-end change breaks, and what happens behind a screen.

Not covered: links between two back ends, automatic link suggestions, and the IDE's "ask" box.

## Surface

### Behavior

- **Link**: @api/Python-Service/app/projects/frontend/linked.py. A shared API contract or a direct link pairs two projects.
- **Stack**: @api/Python-Service/app/projects/stack/. It holds the decided applications of a repository.
- **Versions**: @api/Python-Service/app/projects/linked_versions.py. It gives the live and the newest revision.
- **Callers**: @api/Python-Service/app/projects/frontend/callers.py, shown in the regression check's Routes tab and in the MCP tool `get_impact`.
- **Chat**: @api/Python-Service/app/rag/linked.py and @api/Python-Service/app/agent_tools/linked.py, with the tools `api_handler` and `api_callers`.
- **Web**: @web/src/server/linkedProjectRoutes.ts.

## Normative Behavior

### Stack

1. The stack layer MUST NOT name a framework in its code.
2. WHEN the model returns a decision, the layer MUST refuse folders, files or parsers that do not exist.
3. WHILE the evidence of a repository is unchanged, the layer MUST reuse the stored decision.
4. WHEN an operator corrects a stack, the layer MUST use the correction from then on.
5. The layer MUST mark routes and requests the model extracted as found by AI.

### Impact

6. The callers check MUST match each request against all routes of the back end before it keeps the asked ones.
7. The callers check MUST label each caller as live now, from the next release, or with live unknown, and mark a possible match as possible.
8. The callers check MUST keep "no caller found" apart from "could not check". Code that was read only in part, or an answer of the model that was cut off, counts as "could not check".
9. The callers check MUST report how many requests build their address at run time.
10. Revision cleanup MUST keep the live revision of every linked project. "Newest" follows the time of the commit, and a commit belongs to every branch it was synced from.

### Chat

11. WHEN a chat request arrives, the web server MUST overwrite its linked projects with those the user can read.
12. The answer service MUST drop linked projects from a request without the internal secret.
13. The answer service MUST keep one revision per linked project for the whole answer.
14. WHEN a tool call names a linked project, the tool runner MUST check that project's consent before it reads anything.
15. The answer MUST cite lines of a linked project as `project:path:line`.
16. WHEN a user opens a citation, the web server MUST check the user's access to the cited project.
17. WHEN a paused answer resumes, the runtime MUST continue without linked projects.

## Constraints & Invariants

- Cross-repository results are computed on request and are not stored in reports.
- Projects a user cannot read appear only as a number in linked repositories, callers and chat. An attached API contract still names both sides; see @.archcore/frontend-assist/contract-change-notifications.spec.md.
- Anyone who can read a project may ask for the callers of its routes.
- An answer reads at most five linked projects.
- The core imports no optional module; see @api/Python-Service/app/config/modules.yml.

## Failure Behavior

1. IF a side cannot be read, THEN the check MUST give the reason instead of an empty result.
2. IF the live version is unknown, THEN the chat MUST read the newest and say so, and the callers check MUST NOT report "no caller found".
3. IF a linked project's source may not go to the model, THEN the chat MUST name the project it left out.
4. IF linked projects cannot be resolved, THEN the chat MUST still answer about its own project.
5. IF the stack cannot be decided, THEN the screen MUST ask an operator to choose it.

## Conformance

| Clauses | Check |
|---|---|
| 1-5 | @api/Python-Service/app/tests/test_stack_detection.py |
| 6-10 | @api/Python-Service/app/tests/test_linked_versions_and_callers.py, @api/Python-Service/app/tests/test_linked_projects.py |
| 7, 8 as shown | @web/tests/routeCallers.test.ts, @web/tests/regressionRoutesCallers.test.ts |
| 11, 16 | @web/tests/linkedProjects.test.ts |
| Access invariants | @web/tests/linkedAccess.test.ts, @web/tests/routeCallers.test.ts |
| 12-14, 17 | @api/Python-Service/app/tests/test_linked_chat.py |
| 15 | @web/tests/agentTools.test.ts |
