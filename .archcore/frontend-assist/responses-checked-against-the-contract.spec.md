---
title: "Real Responses Checked in the Browser Against the Fields the Code Reads and the Contract"
status: draft
tags:
  - "api"
  - "frontend"
surface: behavior
---

## Purpose & Scope

Normative for finding bugs that raise no error: a response without a field the front-end code reads, or with another type than the API contract promises. The check runs in the developer's browser while the inspector is open, so no response reaches Developer Assistant.

Not covered: wrong values of the right type, code changed since the last index, and checks in production. It answers the deferred part of @.archcore/frontend-assist/response-shapes-from-runtime-telemetry.rnd.md for local development, without its open question: values never leave the page.

**Why the code's reads come first.** Measured on 2026-12-24 on the first project that uses the inspector: 291 of 380 operations describe their response's fields, but only 51 of 3374 fields are marked required, so "a required field is missing" would almost never fire. The UI map knows which fields the code reads and where (@.archcore/frontend-assist/response-field-reads.spec.md), which is also what makes a difference a bug.

## Surface

- Page script @extension/live-screens/inspect/watch.js: event `shape` with the field names and types of a JSON answer.
- Comparison @extension/live-screens/inspect/contract.js, in the background worker.
- Contract: `GET /api/ide/projects/{project}/contracts` and `GET /api/ide/contracts/sources/{source}/versions/{version}/operation`.
- Panel: problems of the kind `contract` with `findings`, and the button **Check answers**, kept for each site.

## Normative Behavior

### Reading a response

1. The check MUST be off until the developer turns it on for the site. Rationale: the inspector otherwise reads no successful response (@.archcore/frontend-assist/page-problems.spec.md, clause 3).
2. WHEN it is on, the page script MUST read only answers with a 2xx status and a JSON content type, of at most 1 MB, and the same address at most once a second.
3. The page script MUST pass on field names and the types object, array, string, number, boolean and null. It MUST NOT pass on a value or a length, except that a list is empty.
4. A shape MUST be bounded: 8 levels, 500 fields. The first 20 items of a list stand for all. WHEN the level or field bound is reached, fields missing there MUST NOT be reported.
5. WHEN a request does not match one address of the UI map with certainty, its shape MUST be dropped.

### Comparing

6. WHEN the code reads a field and its parent object is in the answer without it, in every item of a list, the field MUST be reported as missing. A parent that is null, empty or in an empty list MUST NOT give a finding.
7. WHEN every place that reads a field also reads it from other requests, the field MUST be reported only if the contract has it, or a field with a similar name is in the answer. Rationale: shared code seems to read each request's fields from all of them.
8. WHEN a contract is attached, a value of a type the contract does not allow, null where it may not be, and a missing field that is required or has a similar name beside it MUST be found too. An empty list where the contract says object MUST NOT count: PHP writes an empty object so.
9. WHEN a field is missing, at most three fields beside it MAY be named as its new name: similar ones that neither the contract nor the code names, and only if they match `^[A-Za-z_][A-Za-z0-9_]{0,63}$`. Rationale: a key can be data.
10. IF the schema uses a keyword the comparison does not know, THEN that part MUST give no finding. IF it allows several shapes and none fits, THEN it MUST give one finding for the whole part.

### Showing

11. A difference in a field the code reads MUST be a problem. Other differences from the contract MUST NOT count as problems; the panel lists them closed, below the problems.
12. A finding MUST name the field, where the code reads it, and what the contract says about it, if there is one.
13. WHEN a contract was used, the panel MUST name it and the date of its version. WHEN its source is missing in the newest revision, the panel MUST say that the contract may be the outdated side.
14. WHEN a list is empty, the component's details MUST say so at the request. It MUST NOT count as a problem, since an empty list can be right.
15. WHEN each address that had the difference answers right again, the problem MUST leave the list.
16. WHEN the AI or the coding agent gets the problem, it MUST get the findings, and MUST be told that the code, the back end or the contract can be the wrong side.

## Constraints & Invariants

- Shapes stay in the extension. Developer Assistant, the AI and the coding agent receive findings only.
- An answer is read when the page is idle, and the page's own reading is never delayed.
- With the check off, the page script behaves as before.

## Failure Behavior

1. IF no contract is attached or it cannot be read, THEN the fields the code reads MUST still be checked, and the panel MUST say so.
2. IF an answer cannot be read as JSON, THEN the page's request MUST go through unchanged and nothing is reported.

## Known limits

- A field the front end adds to the answer itself looks like a field the back end should send.
- A request whose reads the UI map could not follow is compared with the contract only, so its differences are listed closed.
- The UI map is of the last indexed revision, so line numbers and new code can differ.

## Conformance

@extension/live-screens/inspect/contract.test.js (clauses 3, 4, 6 to 10, 12, 14), @extension/live-screens/inspect/watch.test.js (1 to 3, failure 2), `tests/test_frontend_component_context.py`, @web/tests/ideImpactRoutes.test.ts and @ide/mcp/test_dia_mcp.py (16). Clauses 1, 5, 11, 13 to 16 and failure 1 were also run in Chromium with Vue 3, and the main case with Angular 15 in Chromium and Vue 3 in Firefox 162, on 2026-12-24; those runs are not in the repository. Parsing and reading the shape of an answer of 860,000 characters took 3 to 7 ms.
