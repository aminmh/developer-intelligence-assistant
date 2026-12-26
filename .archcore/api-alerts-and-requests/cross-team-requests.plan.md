---
title: "Cross-Team Requests"
status: draft
tags:
  - "agents"
  - "api"
  - "auth"
  - "frontend"
  - "security"
---

## Goal

Let a developer's coding agent get facts about the other team's project from DIA, and let developers send each other structured requests for the rest, as @.archcore/api-alerts-and-requests/cross-team-requests.spec.md specifies. First deliverable: two lookup tools that are useful even if requests are never built.

| Phase | Result | Size | Can stop here? |
|---|---|---|---|
| 1. Lookup tools | Agents see API changes and find back-end code | Small | Yes |
| 2. Requests | Developers send and answer requests in VS Code | Large | — |
| 3. Trial | A decision to keep or remove Phase 2, based on use | Small | Yes |

## Tasks

### Phase 1: Lookup tools

1. [x] T1 Add `get_api_changes` to the MCP server, over the existing event routes

   - files: @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py
   - covers: cross-team-requests#1-4
   - done when: `python3 -m unittest test_dia_mcp` in @ide/mcp/ passes, with a draft and an unmerged change marked as such, and no acknowledgement sent
   - proof: python3 -m unittest test_dia_mcp in ide/mcp @ 5b258e2

2. [x] T2 Look up the handler of one address, and add the IDE route and `get_api_handler`

   - files: @api/Python-Service/app/projects/frontend/handlers.py @api/Python-Service/app/routers/frontend.py @web/src/server/ideRoutes.ts @ide/mcp/dia_mcp.py @api/Python-Service/app/tests/test_frontend_handlers.py @web/tests/ideImpactRoutes.test.ts @ide/mcp/test_dia_mcp.py
   - covers: cross-team-requests#6-11
   - done when: an endpoint that the front end never calls is found, a teammate token gets no source, and a secret in a handler is redacted
   - proof: pytest tests/test_frontend_handlers.py, npx tsx --test tests/ideImpactRoutes.test.ts, python3 -m unittest test_dia_mcp @ 5b258e2

3. [ ] T3 Tell agents when to use both tools, and release

   - files: @ide/mcp/README.md @ide/mcp/hooks/dia_hooks.py @ide/mcp/test_dia_hooks.py @README.md
   - covers: cross-team-requests#5
   - needs: T1, T2
   - done when: in a real Claude Code session on a front-end project, the agent calls `get_api_changes` before it edits an API call
   - open: the snippet, the session-start hook and version 0.5.0 are done (5b258e2). The check in a real session is left
   - proof: —

4. [ ] T4 Look for real cases before building Phase 2

   - files: this plan's Clarifications
   - covers: none (gate for Phase 2)
   - needs: T3
   - done when: recent messages between front-end and back-end developers (team chat, GitLab merge request comments) are sorted into "DIA can answer" and "needs a person", the counts are recorded here without names, and the user has decided to continue or stop
   - proof: —

### Phase 2: Requests

5. [ ] T5 Add token purpose, the "may ask" right, and a second token for an existing teammate

   - files: @web/src/server/oidcAuth.ts @web/src/server/ideRoutes.ts @web/src/components/config/IdeTokensCard.vue @web/tests/ideRoutes.test.ts
   - covers: cross-team-requests#13, cross-team-requests#15a, cross-team-requests#18
   - needs: T4
   - done when: a token made before this change still works everywhere it did, two tokens of one teammate give the same person in `/api/ide/me`, and that route returns the token's purpose

6. [ ] T6 Store requests, with states, limits, the secret scan and the check for an existing answer. Move the scan function of the work log to `infra`, because the contracts module may not import the handoff module

   - files: @api/Python-Service/app/api_contracts/requests.py @api/Python-Service/app/infra/secret_scanner.py @api/Python-Service/app/handoff/work_log.py @api/Python-Service/app/routers/api_contracts.py @api/Python-Service/app/tests/test_contract_requests.py
   - covers: cross-team-requests#19-22, cross-team-requests#24, cross-team-requests#31-35, cross-team-requests#39, cross-team-requests#F1-F4
   - needs: T4
   - done when: `python -m pytest tests/test_contract_requests.py tests/test_handoff_work_log.py tests/test_module_boundaries.py` passes, with one test for every state change that is allowed and one for each that is not

7. [ ] T7 Close requests from new contract versions

   - files: @api/Python-Service/app/api_contracts/requests.py @api/Python-Service/app/api_contracts/service.py @api/Python-Service/app/tests/test_contract_requests.py
   - covers: cross-team-requests#36-38, cross-team-requests#F5
   - needs: T6
   - done when: tests cover an added field, a removed field, a new endpoint, a list response, a schema that cannot tell, and a change on an unmerged branch, which closes nothing

8. [ ] T8 Add the web routes with their access rules, and the switch per contract

   - files: @web/src/server/ideRequestRoutes.ts @web/src/server/contractRoutes.ts @web/src/components/contracts/ApiContractManager.vue @web/server.ts @web/tests/ideRequestRoutes.test.ts
   - covers: cross-team-requests#12, cross-team-requests#14, cross-team-requests#14a, cross-team-requests#16-17
   - needs: T5, T6
   - done when: a table-driven test calls every route with every kind of token (personal editor, personal agent, teammate with and without "may ask", CI, none), and only the allowed pairs succeed. The list route returns no request written by someone else to an agent token

9. [ ] T9 Deliver requests over the stream and long-polling, to clients that ask for them

   - files: @api/Python-Service/app/api_contracts/events.py @api/Python-Service/app/routers/api_contracts.py @web/src/server/ideRequestRoutes.ts @web/tests/ideRequestRoutes.test.ts @api/Python-Service/app/tests/test_contract_requests.py
   - covers: cross-team-requests#14a, cross-team-requests#26-27, cross-team-requests#30
   - needs: T8, and T1 of @.archcore/api-alerts-and-requests/api-change-alert-delivery.plan.md
   - done when: a client that does not ask for requests receives exactly what it does today, and an agent token that asks for them receives none written by someone else

10. [ ] T10 Add the Requests section and the request page to the extension. In order:
    - T10a the section above API changes, its order, its closed group, the icon number, the new sidebar name, and the note for a token that cannot send or answer;
    - T10b the page for reading and answering, with the buttons Accept, Decline, Need more information;
    - T10c the same page for writing, editing, sending and replying, with the choice of contract and `place` that the screens lack, and "Regenerate API client" on a finished change request;
    - T10d the empty, offline and failed states, which keep typed text.

    - files: @ide/vscode/src/requests.ts @ide/vscode/src/requestPage.ts @ide/vscode/src/tree.ts @ide/vscode/src/extension.ts @ide/vscode/src/model.ts @ide/vscode/package.json @ide/vscode/test/units.test.ts
    - covers: cross-team-requests#15a, cross-team-requests#23, cross-team-requests#25, cross-team-requests#28-29, cross-team-requests#F6
    - needs: T9, and T22 of @.archcore/api-alerts-and-requests/api-change-alert-delivery.plan.md
    - done when: `npm test` in @ide/vscode/ passes, the page works by keyboard and in a light, a dark and a high-contrast theme, and a request full of links, images, `command:` addresses and instructions to an agent is shown as plain text and does nothing

11. [ ] T11 Add `draft_request` and `get_requests` to the MCP server

    - files: @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py @ide/mcp/README.md
    - covers: cross-team-requests#15, cross-team-requests#40-42
    - needs: T8
    - done when: a request waiting for the user's own answer never appears in a tool result, and an `editor` token is refused with the fix

12. [ ] T12 Add the trial summary, the mark "DIA should have answered this", and deletion

    - files: @api/Python-Service/app/api_contracts/requests.py @api/Python-Service/app/data_admin/deletion.py @web/src/components/contracts/ApiContractManager.vue @api/Python-Service/app/tests/test_contract_requests.py
    - covers: cross-team-requests#43-45
    - needs: T6
    - done when: deleting a project removes its requests, and the summary holds no names

13. [ ] T13 Security review by someone who did not write the code, then document and release

    - files: @README.md @ide/mcp/README.md @ide/vscode/README.md, `api-change-alerts.html` on branch `gh-pages`
    - covers: conformance scenarios
    - needs: T7, T10, T11, T12
    - done when: the reviewer has tried to approve a request as an agent, to read the other team's request with an agent token, to read another person's draft and to pass instructions through a request, and each finding is fixed or listed in the spec's Remaining Risks

### Phase 3: Trial

14. [ ] T14 Turn requests on for one contract, with one front-end and one back-end team, for a month

    - files: this plan's Clarifications
    - covers: none
    - needs: T13
    - done when: 30 days have passed, and the summary is recorded here

15. [ ] T15 Decide: keep, change or remove

    - files: this plan
    - covers: none
    - needs: T14
    - done when: the decision and its reason are recorded. If it is "remove", Phase 2 is deleted, not left switched off

**Suggested rule for T15:** remove the feature if there were fewer than 10 real requests, or if DIA should have answered more than half of them. In the second case, improve the lookup tools instead. These limits are a suggestion, not a measurement.

## Acceptance Criteria

- Phase 1: an agent on the front-end project can say what changed in the API and which back-end code answers an endpoint, with file, line and commit.
- Phase 2: a request goes from an agent's draft to `done` without either developer leaving VS Code, except to write and commit the change itself.
- No path in the product lets a request start anything on another computer, or lets an agent token send or answer.
- With requests off, DIA behaves as it did before Phase 2.

## Risks

| Risk | Handling |
|---|---|
| Nobody uses it | T4 looks for real cases first, and T15 removes it if use stays low |
| One more feature to maintain, as the Platform team warned | It reuses the sidebar, stream, tokens and contract store, and adds one page. It lives in the `frontend` module and can be deleted whole |
| An agent approves for its developer | T5 and T8 separate the tokens, and T13 tests it |
| Text from the other team manipulates an agent | The answering agent never receives it (T11), and it is shown as plain text (T10) |
| Every token in use today counts as an agent token, so nobody can send or answer at first | The extension says so in the Requests section (T10a), and an administrator can give a teammate an `editor` token (T5). Alerts keep working |
| An agent is given the `editor` token | The MCP server refuses the request tools and asks for an agent token (T11). All other tools keep working |

## Dependencies

- @.archcore/api-alerts-and-requests/api-change-alert-delivery.plan.md: its Phase 1 must come first. T1 changes how the extension polls (needed by T9), and T22 adds the icon number and the groups (needed by T10). Its Phase 2 makes `get_api_changes` and closing faster, but is not required.
- @.archcore/frontend-assist/ide-tokens-are-personal-read-only-bearer-tokens.adr.md: T5 amends it.
- @.archcore/modules/optional-modules.spec.md: requests belong to the `frontend` module.

## Clarifications

- 2026-12-25: written against branch `release.1.10.0` at `f2df7dd`.
- 2026-12-25: Phase 1 is built on branch `feature/api-change-alert-delivery`, except the check in a real session (T3). Phase 2 waits for the user's decision in T4.
- 2026-12-25: recommended order across both plans: alert delivery Phases 1 and 2, then this plan's Phase 1, then the decision in T4.
- 2026-12-25: T10 grew from a panel group to a section and a page, after the extension's UI was reviewed. Screens for T10, and for T22 of the alert delivery plan: https://claude.ai/artifact/7TD2CsEB4tXPdnMjaZQhAh. Their colors are samples; the extension must use the colors of the user's VS Code theme.
- 2026-12-25: reviewed against the code. T5, T8, T9 and T10 now cover old tokens, a second token for teammates, and keeping the other team's text away from agent tokens. The reasons are in the spec's Clarifications.
- 2026-12-25: tasks get their `proof` line when their phase starts. Phase 1 has them.
- Counts for T4 and the summary for T14: to be recorded.
