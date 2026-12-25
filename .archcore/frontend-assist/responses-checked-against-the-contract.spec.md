---
title: "Real Responses Checked Against the API Contract in the Browser"
status: draft
tags:
  - "api"
  - "frontend"
surface: behavior
---

## Purpose & Scope

Normative for finding bugs that raise no error: a response that does not have the shape the API contract promises. The check runs in the developer's browser while the inspector is open, so no response reaches Developer Assistant. Not built yet: @.archcore/frontend-assist/page-problems-next-steps.plan.md, Phase 2.

Not covered: wrong values of the right type, front-end code that reads the wrong field of a correct response, and checks in production. It answers the deferred part of @.archcore/frontend-assist/response-shapes-from-runtime-telemetry.rnd.md for local development, without its open question: key names stay in the browser.

## Surface

- Page script: the shape of a JSON response, as key paths with value types.
- Contract: `GET /api/ide/contracts/sources/{source}/versions/{version}/operation` (exists).
- Panel: problems of the kind `contract`, and a switch "Check responses" for each site.

## Normative Behavior

### Reading a response

1. The check MUST be off until the developer turns it on for the site. Rationale: the inspector otherwise reads no successful response (@.archcore/frontend-assist/page-problems.spec.md, clause 3).
2. WHEN it is on, the page script MUST read a response only if its request matches one contract operation with certainty, its type is JSON and it is at most 1 MB.
3. The page script MUST pass on key paths and the types object, array, string, number, boolean and null. It MUST NOT pass on a value or a length, except that a list is empty.
4. A shape MUST be bounded: 8 levels, 500 paths, the first 20 items of a list. WHEN a bound is reached, missing fields below it MUST NOT be reported.

### Comparing

5. WHEN a field the contract requires is missing, the panel MUST report it.
6. WHEN a field has a type the contract does not allow, or is null where it may not be, the panel MUST report it.
7. WHEN the status is not one the operation lists, the panel MUST report it.
8. WHEN a required field is missing and the same object has keys the contract does not name, the panel MUST name at most three of them as a possible rename, and only keys that match `^[A-Za-z_][A-Za-z0-9_]{0,63}$`.
9. WHEN a list is empty, the component's details MUST say so. It MUST NOT count as a problem, since an empty list can be right.
10. IF the schema uses a keyword the comparison does not know, or allows several shapes and none of them fits, THEN that part MUST give no finding or one finding for the whole part, never a guess about one field.

### Showing

11. WHEN a finding is shown, it MUST name the operation, the field's path, what the contract says and what came.
12. WHEN the contract version comes from an older revision than the back end's newest, or its source is missing, the panel MUST say that the contract may be the outdated side.
13. WHEN the UI map knows that the component reads the field, the finding MUST say so and come first.
14. WHEN a later response of the same operation has the field right, the finding MUST leave the list.

## Constraints & Invariants

- Shapes stay in the extension. Developer Assistant, the AI and the coding agent receive findings only.
- Reading a response adds at most 10 ms to the page for each request, in idle time, and never delays the page's own reading.
- With the switch off, the page script behaves as before.

## Failure Behavior

1. IF no contract is attached, or the operation has no response schema, THEN the panel MUST say so once for the site.
2. IF a shape cannot be read, THEN the page's request MUST go through unchanged and nothing is reported.

## Conformance

Planned: `extension/live-screens/inspect/shape.test.js` (clauses 3, 4), `contract.test.js` (5 to 12), `watch.test.js` (1, 2, failure 2).
