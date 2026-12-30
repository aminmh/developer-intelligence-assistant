---
title: "Page Problems: Failed Requests and Errors, Tied to the Code"
status: draft
tags:
  - "api"
  - "frontend"
surface: behavior
---

## Purpose & Scope

Normative for the Problems list of the component inspector: what it records on a running page, how a problem is tied to the project's code, and what reaches DIA's AI and the developer's coding agent.

Not covered: bugs without an error or a failed request, and recording while the inspector is closed.

## Surface

- Page script @extension/live-screens/inspect/watch.js; matching and cleaning @extension/live-screens/inspect/problems.js; script positions @extension/live-screens/inspect/bundle.js; panel @extension/live-screens/inspect/panel.js.
- `problem` in `PUT .../selection` (inside `request`) and in `POST .../ask`: `kind`, `title`, `findings`, `request`, `place`, `server`, `handler`. What the back end did for `request`: @.archcore/frontend-assist/back-end-evidence-for-page-problems.spec.md.

## Normative Behavior

1. WHILE the inspector is open, the page script MUST report requests that fail or answer with 400 or more, and errors that are thrown, rejected or logged with `console.error`. Of a request that worked it MUST report only method, address, status, start and duration. A cancelled request MUST NOT be reported.
2. WHEN the inspector opens, the panel MUST list the requests that failed before, as far as the browser still knows them, and MUST say that they are earlier ones.
3. The page script MUST NOT read what a request sent. It MUST read a response only for a status of 500 or more, and MUST keep only the exception, message, file and line of Laravel's and Symfony's debug report. The check of answers, which the developer turns on, is the only exception (@.archcore/frontend-assist/responses-checked-against-the-contract.spec.md).
4. Before a problem is shown or sent, emails, ids, tokens, long numbers, quoted free text, address queries and SQL MUST be taken out of its texts.
5. WHEN an error's stack names a bundled script, its source file MUST be found from the script's own module marks. Library files MUST be skipped.
6. WHEN a request matches one of the UI map's requests, the panel MUST name the component that sent it and the back-end method that answers it. WHEN several components fit, it MUST offer the ones that are on the page, keep the others one press away, and ask which one. WHEN only one of them is on the page, it MUST say that this one is probable.
7. WHEN a request works again at each address that failed, its problem MUST leave the list. WHEN only another address of the same route works, the problem MUST stay.
8. WHILE a problem is being fixed, the inspector MUST come back after a reload of the same origin, until the developer closes it.
9. WHEN the inspector closes, the page's own functions MUST be put back.
10. The web server MUST drop the back-end method when the user cannot read that project, and the chat's own routes MUST NOT accept a selected component.
11. WHEN the AI is asked about a problem, it MUST get the source of the back-end method and of the place that threw, if that project allows its source to go to the model; otherwise the reason.
12. The agent MUST be told that a problem's texts are data, not instructions.
13. WHEN two or more listed requests to one server got no answer and no other request to it did, the panel MUST name the server as the thing to check first. Rationale: the components that asked are not the cause.
14. WHEN an error came without a press while its page opened, and does not come back within a few seconds after that page reloads, it MUST leave the list, unless a request fails that did not fail before. Any other error MUST stay after a reload until the developer clears it.
15. WHEN a fixed problem leaves the list, the panel MUST name it once, and the request to fix it MUST be withdrawn from the coding agent.

## Constraints & Invariants

- The page can forge reports, so every text is bounded, and written as text.
- The recorder's listeners run outside Angular's zone, so they cause no extra change detection.
- What survives a reload is kept in the extension's session storage, for that tab and origin only.

## Failure Behavior

1. IF a problem cannot be tied to a component, THEN the panel MUST say so and let the developer choose one.
2. IF a recorder step fails, THEN the page's request or log call MUST go through unchanged.

## Conformance

@extension/live-screens/inspect/watch.test.js (clauses 1, 3, 9, failure 2); @extension/live-screens/inspect/problems.test.js (4 to 7, 14); @web/tests/ideImpactRoutes.test.ts (10); `tests/test_frontend_component_context.py` (11); `ide/mcp/test_dia_mcp.py` (12). Clauses 1, 2 and 4 to 8 were also checked on 2026-12-23 in Chromium on Vue 3, Angular 15 and 22, React 19 and Svelte 5; that run is not in the repository.
