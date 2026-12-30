---
title: "Request Handlers: From a Front-End Request to the Back-End Code That Answers It"
status: draft
tags:
  - "api"
  - "frontend"
surface: behavior
---

## Purpose & Scope

Normative for how DIA finds the controller method or function behind each request of a front-end project's UI map. Code: @api/Python-Service/app/projects/frontend/handlers.py. Read by the component inspector (@.archcore/frontend-assist/component-inspector.spec.md). Also normative for when those routes were last recorded: @api/Python-Service/app/projects/frontend/request_usage.py.

Not covered: what the handler calls (services, queries), and routes registered at run time, which @api/Python-Service/app/projects/backend_routes.py does not see.

## Surface

- `GET /api/ide/projects/{project}/request-handlers`: `back_ends`, each with `project_id`, `matched_by`, `available`, `reason` or `handlers`, a map from "METHOD address" to `handler`, `file`, `line`, `route`, `declared` and, when not certain, `possible`; and `hidden`, the number of back ends left out.
- `GET /api/ide/projects/{project}/api-handler?method=&path=&source=1`: the same for one address, also one the front end never calls. Each back end has `commit_sha` and `handlers`, a list; with `source`, a handler has its own lines. The rules are clauses 6 to 11 of @.archcore/api-alerts-and-requests/cross-team-requests.spec.md.
- `GET /api/ide/projects/{project}/request-usage`: `back_ends`, each with `project_id`, `available`, `reason`, `window_hours`, `since` (the first request Runtime has) and `routes`, a map from the handler's `route` to `requests` and `last`; and `hidden`.

## Normative Behavior

1. A project's back ends MUST be the providers of the contracts it consumes, the providers it is linked to, and the projects that own such a contract. Rationale: an owner that was never attached as provider needs no setup.
2. WHEN a request matches a route, the answer MUST name the handler, its file relative to the revision and the line of the method.
3. WHEN a Laravel or Symfony method is not in the controller, it MUST be looked for in the class's traits, then in its parents and their traits.
4. WHEN a method is in none of the project's files, the answer MUST give the class's own place, or no file when the class is not in the project.
5. WHEN several routes match, the one with the most equal segments MUST win.
6. WHEN a value the front end fills in stands where the route has fixed text, when several handlers fit equally well, or when the address names a host, the answer MUST be marked `possible`, with at most three.
7. WHEN no route matches, the answer MUST leave the request out.
8. The web server MUST leave out back ends the caller cannot read, and MUST give their number without their names.
9. The usage of a route MUST count every stored revision of the back end within Runtime's retention, whoever sent the request, and MUST leave out traces imported from Sentry.
10. WHEN Runtime has requests of a back end but none of a route, the route MUST have 0 `requests`. WHEN Runtime has none of the back end at all, the back end MUST have `available` false and a reason. Rationale: without telemetry, 0 would mean "not measured".

## Constraints & Invariants

- Both projects are read at their newest ready revision, which may not be the code that is running.
- Routes with their handlers are kept per source archive. An answer without routes is not kept, since the parser may have been unavailable.

## Failure Behavior

1. IF a back end has no indexed revision or its routes cannot be read, THEN it MUST be listed with `available` false and the reason, and the others MUST still answer.

## Conformance

@api/Python-Service/app/tests/test_frontend_handlers.py (clauses 1 to 7, failure 1); @web/tests/ideImpactRoutes.test.ts (clause 8); @api/Python-Service/app/tests/test_request_usage.py (clauses 9 and 10).
