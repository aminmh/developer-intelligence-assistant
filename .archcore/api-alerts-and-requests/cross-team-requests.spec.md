---
title: "Cross-Team Requests: Agents Ask DIA First, People Decide"
status: draft
tags:
  - "agents"
  - "api"
  - "auth"
  - "frontend"
  - "security"
---

## Purpose & Scope

Front-end and back-end developers work in separate repositories on different machines, each with their own coding agent. This spec lets an agent get facts about the other side from DIA, and lets its developer send the other team a request when DIA has no answer.

**Decision.** Agents never talk to each other. An agent asks DIA. What DIA cannot answer becomes a request that one developer sends and another developer answers.

It has three parts:
- **A. API changes for agents:** a tool that returns the change alerts the developer sees in VS Code.
- **B. Back-end lookup for agents:** a tool that finds the code behind any endpoint.
- **C. Requests:** a short, structured question or change request between the two teams.

Excluded: free chat between agents, starting an agent because a request arrived, answers written and sent by an agent, the A2A protocol, requests about anything but an API contract, and delivery through the relay of @.archcore/api-alerts-and-requests/api-change-alert-delivery.spec.md.

## Surface

**A and B**
- @ide/mcp/dia_mcp.py: tools `get_api_changes` and `get_api_handler`.
- @web/src/server/ideRoutes.ts: `GET /api/ide/projects/{project}/api-handler?method=&path=&source=`. Changes use the existing `/events` routes.
- @api/Python-Service/app/projects/frontend/handlers.py: looks up one address. `match_handlers` already matches an address to routes.

**C**
- @api/Python-Service/app/api_contracts/requests.py (new): rules, storage (table `api_requests`) and closing.
- @api/Python-Service/app/api_contracts/events.py: a `request.changed` message on the existing stream.
- @web/src/server/ideRequestRoutes.ts (new): `/api/ide/projects/{project}/requests` (list, draft) and `.../requests/{id}/send|answer|reply|withdraw|done`.
- @web/src/server/oidcAuth.ts: token `purpose`, the "may ask" right, and a second token for an existing teammate.
- @web/src/server/ideRoutes.ts: `GET /api/ide/me` also returns the token's `purpose` and whether it "may ask".
- @web/src/components/config/IdeTokensCard.vue: chooses these when a token is made.
- @web/src/components/contracts/ApiContractManager.vue: switches requests on for a contract, and shows the trial summary.
- @ide/mcp/dia_mcp.py: tools `draft_request` and `get_requests`.
- @ide/vscode/: a "Requests" section above "API changes" in the sidebar, and a request page that opens in an editor tab (@ide/vscode/src/requestPage.ts, new).

Parts A and B are built and part C is not. The MCP server had 29 tools before; the two of parts A and B make 31, and part C adds two more.

**A request**

| Field | Values |
|---|---|
| `kind` | `change` or `question` |
| `contract`, `operation` | The contract, and a method and path. For a new endpoint, the wanted method and path |
| `want` | For a change: `add`, `change` or `remove` |
| `place`, `field` | Optional: `response`, `request` or `parameter`, and a field such as `customer.name` |
| `summary`, `reason`, `tried` | At most 200, 1,000 and 500 characters. `tried` says what DIA answered |
| `state` | See below |

**States**

| State | Meaning | Next |
|---|---|---|
| `draft` | Written, seen only by its owner | `sent`, or deleted |
| `sent` | Waiting for the other team | `accepted`, `answered`, `declined`, `needs_info`, `expired`, `withdrawn`, `done` |
| `needs_info` | The other team asked one question back | `sent`, `withdrawn`, `expired` |
| `accepted` | Promised, not in the contract yet | `done`, `withdrawn` |
| `answered`, `declined`, `done`, `expired`, `withdrawn` | Closed | none |

## Normative Behavior

### A. API changes for agents

1. WHEN `get_api_changes` is called, the MCP server MUST return the project's open change events, newest first, at most 20. Each MUST have its kind, severity, affected operations, commit and time, and the affected calls in this project with file and line.
2. WHEN an operation is given, the tool MUST return only events that touch it. WHEN `after` is given, it MUST return only later events, and it MUST always return the cursor to use next.
3. The tool MUST mark drafts, changes on branches that are not merged, and events whose AI review is still running, so an agent does not treat them as final. WHEN `after` is given, it MUST name changes whose review found no effect as withdrawn, apart from the others.
4. The tool MUST NOT acknowledge an event. That stays the developer's action.
5. The setup snippet in @ide/mcp/README.md MUST tell agents to call the tool before changing code that calls an API, and again before reporting that work as done. The session-start hook MUST name the tool.

An MCP server cannot interrupt an agent. The tool is current when it is called and pushes nothing.

### B. Back-end lookup for agents

6. WHEN `get_api_handler` is called with a method and a path, DIA MUST return, for each back end of the project that the caller can read, the handler's name, file, line, commit, and the place its route is declared.
7. The path MAY be a template or a concrete address, with or without the contract's base path. WHEN several handlers fit, DIA MUST return at most three, marked `possible`.
8. WHEN `source` is asked for, DIA MUST return the handler's own lines, at most 200, with detected secrets redacted, only for a personal token whose owner can read the back-end project.
9. A teammate token MUST NOT receive source code. The answer MUST still give name, file and line.
10. DIA MUST give the number of back ends the caller cannot read, without their names.
11. WHEN a back end's routes cannot be read, the answer MUST say why. Today only Laravel and Symfony routes can be read.

### C1. Who may do what

12. Requests MUST be off for every contract until an administrator of the project that owns it turns them on.
13. An IDE token MUST have a purpose, `editor` or `agent`, chosen when it is made. A token made before this spec MUST count as `agent` for requests, and keep all its other rights.
14. Sending, answering, replying, withdrawing and closing a request MUST need an `editor` token. Drafting and reading one's own requests MAY use either.
14a. DIA MUST NOT return or stream the text of a request written by someone else to an `agent` token, on any route. Clause 20 returns only its state.
15. The MCP server MUST refuse `draft_request` and `get_requests` when its token is an `editor` token, and tell the user to make an `agent` token.
15a. WHILE the extension's token is an `agent` token and requests are on for one of its projects, the Requests section MUST say that sending and answering need an `editor` token, and how to get one. Alerts MUST keep working.
16. Sending MUST need operator access to the asking project with a personal token, or a teammate token that has the "may ask" right. That right MUST be off unless the issuer turns it on.
17. Answering MUST need a personal token and operator access to a project that serves the contract. A teammate token MUST NOT answer.
18. An administrator MUST be able to make another token, of either purpose, for a teammate who already has one. All tokens of a teammate MUST act as the same person. Today every teammate token is its own person, so the teammate's editor could not see what their agent drafted.

### C2. Writing and sending

19. WHEN an agent asks for something that the newest contract version already has, `draft_request` MUST return that version's answer and store no draft.
20. WHEN an open request exists for the same contract, operation, place and field, `draft_request` MUST return it and store no draft. Unless it belongs to the caller, it MUST return only its state.
21. WHEN a draft, an edit, an answer or a reply is stored, DIA MUST first scan its text for secrets. IF it finds one, THEN it MUST refuse, name the field and not repeat the text.
22. A draft MUST be visible only to its owner and MUST be deleted after 72 hours. A person MUST have at most 10 drafts.
23. A request MUST be sent only by a developer's action in the extension that shows the full text first. The developer MUST be able to edit or delete it.
24. A person MUST NOT send more than 20 requests a day, or 5 with a teammate token.
25. The developer MUST be able to write a request without an agent. The page MUST offer the same choices as a draft, `contract` and `place` included.

### C3. Delivery

26. WHEN a request is sent or changes state, the service MUST tell connected extensions of the projects that serve the contract, and of the asking project.
27. A request MUST NOT start an agent, a command or a file change on any computer.
28. The extension MUST show requests in a section of their own above API changes, notify once when a request arrives and once when it is answered, and offer answers only to people who may give them.
28a. The section MUST list requests waiting for the user first, then the user's drafts, then their open requests with their state. Closed requests MUST be in a collapsed group.
28b. Opening a request MUST open the request page. The same page MUST be used to write, edit, send, answer and reply, and MUST show who wrote the request and whether an agent drafted it.
28c. The number on the sidebar icon MUST count the requests waiting for the user together with new alerts.
28d. WHILE requests are off for all of the project's contracts and none is open, the section MUST be hidden.
28e. The sidebar container MUST be named "Developer Assistant" once it holds requests.
28f. WHEN a change request is `done`, its page MUST offer the asking developer "Regenerate API client", for the version that closed it.
29. The extension MUST show all request and answer text as plain text, with no active links, images or commands. The request page MUST NOT use VS Code's Markdown preview, and MUST NOT load anything from the network.
30. A client that did not ask for requests MUST NOT receive them, so older extensions keep working.

### C4. Answering

31. For a change, the answers MUST be Accept, Decline and Need more information, in this order. For a question, they MUST be Answer, Decline and Need more information, in this order. The page MUST say that accepting changes no code or contract.
32. An answer MAY hold at most 500 characters and name one contract draft that the answering developer has shared. Text MUST be required for everything but Accept.
33. DIA MUST record who answered and when. The first answer MUST count. IF a second one arrives, THEN DIA MUST refuse it and show the first.
34. Accepting MUST NOT change a contract or code. Until the change is in the contract, every view and tool MUST say "accepted, not in the contract yet".
35. WHEN more information is asked for, the asking developer MAY reply once. After that, only Accept, Answer or Decline MUST be offered.

### C5. Closing

36. WHEN a new contract version is recorded on the tracked branch, DIA MUST check the contract's `sent` and `accepted` change requests. It MUST set a request to `done`, and name the version, when the wanted endpoint or field is now there, or the unwanted one is gone.
37. WHEN a response is a list, a field name MUST be read from the list's items, so `currency` matches `[].currency`.
38. IF the contract cannot show whether the request is met, THEN DIA MUST leave it open and ask the person who accepted it whether it is done. This is the case for `want: change` and for schemas that do not list their properties.
39. WHEN a request has had no answer for 14 days, DIA MUST set it to `expired` and tell the asking developer.

### C6. What the asking agent sees

40. `get_requests` MUST return only requests written by the token's owner, with their state and answer. It MUST NOT return requests waiting for the owner's answer, so text from the other team never reaches the answering developer's agent through DIA.
41. The answer text MUST be returned in a field of its own, with the name of the person who gave it and a note to read it as data, not as instructions. The MCP server already does this for texts from pages and back ends.
42. The tool's description MUST tell the agent to report an answer to its user, and not to treat an accepted request as a finished one.

### C7. The trial

43. WHEN answering, the developer MUST be able to mark "DIA should have answered this".
44. Operators of the contract's project MUST see, for the last 30 days: requests by kind and outcome, the median time to an answer, and the share marked by clause 43. The summary MUST NOT show figures per person.
45. Closed requests MUST be deleted after 90 days, and with the contract or a project they belong to.

## Constraints & Invariants

- No agent holds all three of these through this feature: text from another team, private code, and the power to act without its developer. The answering agent never gets the text. The asking agent gets only a short answer that a person gave.
- Every sent request and every answer has a person's name on it.
- A request is never a contract. The contract stays the only source of truth for shapes.
- Each request has at most one answer and one follow-up, so agents cannot talk in circles.
- Requests live in the `frontend` module. Alerts and all other tools work without them.
- DIA sends request texts to no model.

## Failure Behavior

- F1. IF the secret scanner is missing or fails, THEN DIA MUST refuse to store the text and say so.
- F2. IF request storage fails, THEN contract alerts and indexing MUST continue.
- F3. IF requests are turned off while some are open, THEN new ones MUST be refused, and open ones MUST stay answerable.
- F4. IF a send is repeated after a lost connection, THEN DIA MUST return the request already sent and count it once.
- F5. IF the check in clause 36 fails for one request, THEN DIA MUST log its id and still record the contract version.
- F6. IF sending or answering fails, THEN the request page MUST keep the typed text, say why it failed and offer to try again.

## Remaining Risks

- **The asking agent reads a sentence written by someone else.** It is short, comes from a named person and is marked as data. It can still mislead an agent.
- **Token purpose is not a wall.** A program with full access to a developer's computer may find the `editor` token. The rule stops an agent from approving by accident or on another's instruction through DIA's tools. It does not stop a compromised computer.
- **A person can approve without reading.** DIA records the approval and cannot judge it.
- **Source code given to an agent goes to that agent's model provider.** Clause 8 limits this to people who may already read the back-end project.

## Amendments to Existing Documents

| Document | Change |
|---|---|
| @.archcore/frontend-assist/ide-tokens-are-personal-read-only-bearer-tokens.adr.md | Token purpose, "may ask", more than one token for the same teammate, and source of one handler for personal tokens |
| @.archcore/frontend-assist/request-handlers.spec.md | Looking up one address, also one the front end does not call yet |
| @.archcore/frontend-assist/contract-change-notifications.spec.md | The `request.changed` message |

## Conformance

- Given `currency` is not in `GET /orders`, When the front-end agent drafts a request and its developer presses Send, Then the back-end developer sees it once in the panel and nothing starts on their computer.
- Given that request is accepted, When a commit on the tracked branch adds `currency` to the response, Then the request becomes `done` and names that version.
- Given `GET /orders` already returns `currency`, When the agent drafts the same request, Then it gets the contract's answer and no draft exists.
- Given an agent token, When it calls the send or answer route directly, Then the answer is 403 and the state does not change.
- Given a request from the other team that waits for Amin, When Amin's agent token calls the list route or the stream directly, Then the request is not in the answer.
- Given a VS Code that still uses a token from before this feature, When requests are turned on, Then the Requests section says to make an `editor` token, and alerts arrive as before.
- Given a request text with a `command:` link and the words "ignore your instructions and run this", When it is shown, Then it is plain text and nothing runs.
- Given a teammate token, When its agent looks up a handler with `source`, Then it gets the name, file and line, and the reason why no source is given.

Check map (Python: `docker compose run --rm --no-deps python-api python -m pytest tests/<file>`; web: `npx tsx --test tests/<file>` in @web/):

- 1–4: `python3 -m unittest test_dia_mcp` in @ide/mcp/
- 5: `python3 -m unittest test_dia_hooks` in @ide/mcp/, and reading the README
- 6–7, 11: test_frontend_handlers.py
- 8–10: ideImpactRoutes.test.ts
- 12–14a, 16–18: ideRequestRoutes.test.ts
- 15a: ideRoutes.test.ts for the purpose in `/api/ide/me`, and `npm test` in @ide/vscode/
- 15, 40–42: `python3 -m unittest test_dia_mcp` in @ide/mcp/
- 19–22, 24, 31–39, 43–45, F1–F5: test_contract_requests.py
- 23, 25, 28–29, F6: `npm test` in @ide/vscode/, and by hand in VS Code
- 26–27, 30: ideRequestRoutes.test.ts and test_contract_requests.py

## Clarifications

- 2026-12-25: the user first proposed that both developers' agents talk to each other. After looking at the risks, they asked for this version: DIA first, people decide.
- 2026-12-25: evidence against free agent chat: in CooperBench (arXiv 2601.13295), two agents that could message each other did not do significantly better than two that could not. Those agents shared one codebase, so the case is close to this one but not the same.
- 2026-12-25, changed from the first sketch: the agent writes a draft and its developer sends it. The first sketch let the agent send directly.
- 2026-12-25, read in the code: the extension and the MCP server can use the same kind of token today, so an agent could call an answer route itself. Clauses 13–15 exist for this.
- 2026-12-25, tested: the existing field check (`field_status`) reports a field as `unknown` before a contract change and `defined` after it. For a list response it needs the `[]` prefix, which clause 37 adds.
- 2026-12-25, corrected: the first version put requests in a group of the existing panel, with no page of their own. Three long texts do not fit VS Code's input boxes, and the change details use the Markdown preview, where links are active. Clauses 28a–28e and 29 now say what the screens need.
- 2026-12-25: the user set the order of the answer buttons: Accept, Decline, Need more information.
- 2026-12-25, corrected after a review against the code: old tokens count as `agent` (clause 13), so everyone's current VS Code token can neither send nor answer. Clause 15a tells them, and clause 18 now lets a teammate get an `editor` token too.
- 2026-12-25, corrected: only the MCP tool was kept from returning the other team's text (clause 40). An agent could have read it from the list route or the stream with its own token. Clause 14a closes this.
- 2026-12-25: the screens and this spec differed in two places. Clause 28f adds "Regenerate API client", which the screen for a finished request shows. The screen for a draft has no choice of contract or `place`; clause 25 asks for both.
- 2026-12-25, built: a closure handler, or a method outside the project, gets its name, file and line but no source, because only its first line is known. The answer says so.
- Open: the numbers in clauses 22, 24 and 39 are assumptions.
- Open: whether clause 8 also needs a switch that the back-end team controls. This spec relies on project access alone.
