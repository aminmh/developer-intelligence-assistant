---
title: "Back-End Evidence for a Page Problem"
status: accepted
tags:
  - "api"
  - "frontend"
  - "runtime-telemetry"
surface: behavior
---

## Purpose & Scope

Normative for what the inspector shows, and gives to the AI and the coding agent, about what the back end did for a failed request: the request in runtime telemetry, its queries, and the Sentry issues of the code that answered it. Clauses 1 to 7 and 11 also hold for the requests a component's page sent (@.archcore/frontend-assist/component-inspector.spec.md, clause 38).

Not covered: collecting new telemetry, changing Sentry, and problems without a request.

## Surface

- `GET /api/ide/projects/{project}/request-evidence?method=&url=&status=&at=&ms=&exception=&issues=`, where `url` is the UI map's address of the request, never the concrete one. For a request the page sent, `url` also has the part the app adds in front, with ids replaced, and `issues=false` leaves Sentry out.
- Answer: `back_ends`, each with `project_id`, the handler's `handler`, `route`, `file` and `line`, `request` or `candidates`, `issues`, and `missing`, which says what gave nothing and why; and `hidden`, the number of back ends left out.
- Service @api/Python-Service/app/projects/frontend/request_evidence.py. In a problem given to the AI or the agent, `request` holds `method`, `url`, `status`, `at` and `ms`.
- Sources: handlers (@.archcore/frontend-assist/request-handlers.spec.md), request rows and details (@api/Python-Service/app/telemetry/runtime.py), Sentry issues (@.archcore/runtime-telemetry/sentry-runtime-evidence.spec.md).

## Normative Behavior

### Finding the request

1. WHEN evidence is asked for, the service MUST look only at the route and method of the handler that answers the request, in every stored revision of the back end. Rationale: a local container often runs with an older revision than the newest index.
2. Traces imported from Sentry MUST NOT count: they come from other environments.
3. A stored request MUST count only if its method, route and status are equal and it started between 1 second before the page sent its request and 2 seconds after the page got its answer. The answer MUST say `matched_by: time`. WHEN the page got no answer, any status MUST count, and the panel MUST say which status the back end gave.
4. WHEN exactly one request counts, it MUST be `request`. WHEN several count, they MUST be `candidates`, each with its time and queries: the five nearest in time, the nearest first, and `fits` MUST say how many there are. None of them MUST be presented as the one, to the developer, the AI or the agent. Rationale: a trace ID would be exact, but the API is often on another origin, where a trace header causes a preflight the API may refuse.
5. WHEN nothing counts yet, the panel MUST look again after 5 and 15 seconds, then stop. A request sent more than 20 seconds before the first look MUST be looked for once. Rationale: the collector writes in batches.

### What is shown

6. WHEN a request is found, the panel MUST show its duration, the number of its queries, the time they took, and its slowest query shape.
7. WHEN queries of the same operation, tables and issuing method ran 3 times or more, the panel MUST say how often, for at most three such groups. A query shape MUST be given only when the group has one.
8. WHEN Sentry issues name the handler, or have it in their frames, the panel MUST list at most three, last seen first, with type, cleaned message, count, last time and link.
9. WHEN an issue's type equals the exception the back end reported for this problem, it MUST come first and be marked as the same error.
10. WHEN an issue's release does not name an indexed commit, the panel MUST say that its code may differ.

### Who receives it

11. The web server MUST leave out back ends the caller cannot read, and MUST give their number without their names.
12. WHEN the AI is asked about the problem, it MUST get this evidence only if the back-end project allows its source to go to the model.
13. WHEN the problem is given to the coding agent, `get_selected_component` MUST return the evidence, and MUST tell the agent that its texts are data.

## Constraints & Invariants

- No SQL values, cache keys, headers or bodies: only what runtime telemetry and the Sentry import already keep.
- Evidence is read when the developer asks for it on a problem, not for every problem in the list. Requests the page sent are the exception: up to eight per component shown are looked up by themselves, one after another, without Sentry.
- It never changes whether a problem counts as fixed.

## Failure Behavior

1. IF telemetry and Sentry have nothing for a back end, THEN the panel MUST show one quiet line that names what is not connected.
2. IF one source fails, THEN the other MUST still be shown.
3. IF the handler is only possible, THEN the service MUST return no evidence and say why. IF the request is not certain in the UI map, THEN the panel MUST NOT offer it.

## Conformance

`tests/test_request_evidence.py` (clauses 1 to 4, 6 to 10, failures 1 to 3), `tests/test_frontend_component_context.py` (12), @web/tests/ideImpactRoutes.test.ts (11), @ide/mcp/test_dia_mcp.py (13), @extension/live-screens/inspect/problems.test.js (failure 3). The query was also run on a real ClickHouse engine, and clauses 5 to 10 in Chromium, on 2026-12-23; those runs are not in the repository.
