---
title: "Applications of a Workspace in the UI Map"
status: accepted
tags:
  - "frontend"
surface: behavior
---

## Purpose & Scope

Normative for how the UI map treats an Nx or Angular CLI workspace, where one package.json serves several applications that share libraries. Code: @api/Python-Service/app/projects/ui_source/workspace.py, @api/Python-Service/app/projects/ui_source/ui_map.py and @api/Python-Service/app/projects/frontend/service.py.

Not covered: monorepos where each application has its own package.json, which are separate entries of `apps` already.

## Surface

- UI map: `workspace_apps` (`root`, `name`, `entry`), and `apps` (roots) on each component and route. Absent when there is one application.
- `GET .../ui-map?app=<root>`: the map of one application. The answer has `app`, the entry of `apps` it is for. `apps` lists the workspace and its applications (`name`, `workspace`).
- MCP: `app` on `get_ui_map` and `get_component`.

## Normative Behavior

1. WHEN `angular.json`, `workspace.json` or a `project.json` declares applications, the extractor MUST take each one's entry file from its build options, else `main` or `index` in its source folder.
2. WHEN nothing is declared, the extractor MUST take the folders directly under `apps/` that have an entry file.
3. The extractor MUST leave out an application without an entry file or without front-end components, and MUST list none when fewer than two are left.
4. WHEN a file is reached from an application's entry through static imports, lazy imports or barrels, its components MUST count as part of that application. A component may be part of several, or of none.
5. WHEN a route list is mounted, its routes MUST belong to the applications whose top-level route lists mount it.
6. A root component MUST wrap only the routes of applications it is part of.
7. WHEN a redirect is resolved, it MUST land on a route of an application it is part of.
8. WHEN several components share a selector, a template's use MUST go to one in an application both are part of, then to the closest in the folder tree.
9. WHEN no `app` is asked for, the service MUST return the whole workspace. Rationale: contract checks, the code graph and test checks read this map and must see every application.
10. WHEN an application of a workspace is asked for, the service MUST return its components, routes, stores and requests only, with request ids matching their positions.
11. An application's requests MUST be those its components or routes can reach, not every request of the API client it shares, and the map MUST say how many others its code holds.

## Constraints & Invariants

- File paths and component ids are relative to `app_root` in every view, so an id means the same component everywhere.
- One map is cached per source; an application's map is cut from it on request.
- Membership follows imports, as a development bundle does. A barrel brings in everything it exports, so a component can count as part of an application that never renders it.

## Failure Behavior

1. IF the folder asked for is no application, THEN the service MUST answer 400.

## Conformance

`tests/test_frontend_workspace.py`; the inspector's choice of application: @extension/live-screens/inspect/match.test.js.
