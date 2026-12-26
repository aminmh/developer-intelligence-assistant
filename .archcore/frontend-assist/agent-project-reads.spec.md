---
title: "Agent Reads: Quality, Release Gate, Existing Implementations and the UI Graph"
status: draft
tags:
  - "api"
  - "frontend"
---

## Purpose & Scope

Normative for three reads coding agents get through the IDE API and the MCP server: a project's quality reports and release gate, a ranked list of existing code for a feature description, and component impact answered from the code graph, into which the UI map is written. Dependents: coding agents over @ide/mcp/dia_mcp.py, the IDE routes in @web/src/server/ideRoutes.ts, and change impact in @api/Python-Service/app/api_contracts/service.py.

Not covered: starting assessments or regression checks, accepting gate findings, and semantic (embedding) search; the ranking reads names, paths and summaries only.

## Surface

- IDE routes: `GET /api/ide/projects/{project}/quality-reports`, `.../quality-reports/latest`, `.../quality-reports/{reportId}`, `.../existing?query=`, `.../components/impact?component=`, and `GET` and `PUT .../selection`.
- Service: `existing_implementations(project_id, query)` and graph writes in @api/Python-Service/app/projects/frontend/service.py; route in @api/Python-Service/app/routers/frontend.py; graph statements in @api/Python-Service/app/inspection/graph.py.
- Graph labels in the revision's collection: `UiComponent`, `UiRoute`, `UiRequest`; edges `RENDERS` (route to component), `USES` (component to component), `REQUESTS` (component to request), `WRAPS` (layout to route).
- MCP tools: `get_quality_report`, `get_release_gate`, `find_existing_implementation`, `get_component_impact`, `get_selected_component`.

## Normative Behavior

1. WHEN a token that can read the project requests its quality reports, the web server MUST return them newest first, unchanged.
2. WHEN such a token requests `latest` or one report id, the web server MUST return that one report.
3. WHEN `get_quality_report` is called, the MCP server MUST return category scores and at most 20 findings, most severe first.
4. WHEN `get_release_gate` is called with a commit or branch and an environment, the MCP server MUST return outcome, reasons and blocking findings.
5. WHEN a feature description arrives, the UI map service MUST rank routes, components, stores, requests and operations by the description's words.
6. WHEN ranking, the service MUST weigh a word matched in a name or route path above a word matched only in a file path.
7. WHEN `find_existing_implementation` is called, the MCP server MUST return at most 20 matches with kind, name, file and matched words.
8. WHEN a revision's UI map is built, the service MUST write its components, routes, requests and their edges into the code graph.
9. WHEN a component's impact is asked for, the contract service MUST return its screens, through embedders and layouts, its requests and their operations.
10. WHEN `get_component_impact` is called, the MCP server MUST return those screens, requests and operations, and where they came from.
11. WHEN a token that can read the project saves a selection, the web server MUST keep it for that token's owner and project only, replacing the one before, for one hour and in memory only.
12. WHEN `get_selected_component` is called, the MCP server MUST return the owner's selected component with its details, screens, operations and the back-end code behind its requests, its file's path when that file is in the agent's checkout, and what the user typed for the agent in the panel.
13. WHEN nothing is selected, or the component is no longer in the UI map, `get_selected_component` MUST fail with what the user has to do.
14. WHEN a selection is older than 15 minutes, `get_selected_component` MUST ask the agent to confirm it with the user.

## Constraints & Invariants

- The MCP server MUST NOT offer a tool that starts an assessment or accepts a gate finding.
- The MCP server MUST start a check only through `validate_changes`. Rationale: the user allowed a personal IDE token to start this one kind of check (@.archcore/regression/coding-agents-verify-changes-through-mcp-over-ide-tokens.adr.md).
- Graph writes MUST replace the revision's previous UI nodes, so a rebuilt map leaves no stale edges.
- A ranked match MUST name the words it matched, so an agent can judge the match.

## Failure Behavior

1. IF the project has no quality report, THEN the web server MUST answer 404, and `get_quality_report` MUST say no assessment has run.
2. IF Neo4j is unavailable, THEN building the UI map MUST still succeed, and impact MUST come from the cached map with `source` `ui_map`.
3. IF a description holds no word of 3 or more letters, THEN the service MUST refuse it with 400.

## Conformance

An implementation conforms when it satisfies every MUST clause, invariant and failure rule above.

Given an `OrdersPage` route rendering `OrderRow`, which requests `GET /api/orders`,
When `get_component_impact` is called for `OrderRow`,
Then it returns the `OrdersPage` route, that request, and its operation, with `source` `graph`.

Check map (web: `npx tsx --test`; pytest in the `python_api` container; MCP with `python3 -m unittest`):
- 1-2, F1: `web/tests/ideRoutes.test.ts` "quality report"
- 3-4, F1: `ide/mcp/test_dia_mcp.py` `QualityAndGateTest`
- 5-6, F3: `tests/test_frontend_ui_map.py` `existing_implementations`
- 7: `ide/mcp/test_dia_mcp.py` `ExistingImplementationTest`
- 8, F2: `tests/test_frontend_ui_map.py` `ui_map_in_graph`
- 9-10, F2: `tests/test_contract_agent_lookups.py` `component_impact`
- 11: `web/tests/ideImpactRoutes.test.ts` "a selection"
- 12-14: `ide/mcp/test_dia_mcp.py` `SelectedComponentTest`