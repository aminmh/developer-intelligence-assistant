---
title: "Close the Remaining Front-End Assistance Gaps"
status: draft
tags:
  - "api"
  - "frontend"
---

## Goal

Deliver the remaining front-end assistance outcomes in six phases, response-field reads first. Each phase ships as its own PR into the current release branch, with its user-guide change on `gh-pages`.

## Declared Delta

- create adr frontend-tool-results-come-from-ci-uploads
- create prd close-front-end-assistance-gaps
- create spec response-field-reads
- create plan close-front-end-assistance-gaps
- amend spec ui-map-js-ts-facts: output gains `field_reads`, `field_reads_incomplete`, `response_type` (Phase 1)
- amend spec contract-conformance-findings: finding `field-unknown`, impact field `field_readers` (Phase 1)
- create spec per capability of Phases 2–6, at each phase's expansion

## Tasks

### Phase 1: Response field reads

1. [x] T1 Record field reads from awaited, destructured, then-chained and iterated request results

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/projects/frontend/field_reads.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: response-field-reads#1-4, response-field-reads#F1
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k "field_reads_from_awaited or untraceable_reads"` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k "field_reads_from_awaited or untraceable_reads"` @ 977a64e

2. [x] T2 Carry request results returned by services and hooks into calling components

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/projects/frontend/field_reads.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: response-field-reads#5-6
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k field_reads_follow_returned_results` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k field_reads_follow_returned_results` @ dc974fc

3. [x] T3 Attribute reads of generic-typed values and Angular or Vue template reads to requests

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/projects/frontend/field_reads.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: response-field-reads#7-8
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k field_reads_from_typed_values` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k field_reads_from_typed_values` @ 2e71789

4. [x] T4 Resolve field paths against 2xx response schemas and report unknown fields

   - files: @api/Python-Service/app/api_contracts/conformance.py @api/Python-Service/app/tests/test_contract_agent_lookups.py @api/Python-Service/app/projects/frontend/field_reads.py
   - covers: response-field-reads#9-10, response-field-reads#F4
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_contract_agent_lookups.py -k field_paths_resolve` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_contract_agent_lookups.py -k field_paths_resolve` @ b332c4d

5. [x] T5 Filter consumers and change impact by response field, keeping untraced readers as unknown

   - files: @api/Python-Service/app/api_contracts/conformance.py @api/Python-Service/app/api_contracts/service.py @api/Python-Service/app/routers/api_contracts.py @web/src/server/ideRoutes.ts @web/tests/ideRoutes.test.ts @api/Python-Service/app/tests/test_contract_agent_lookups.py
   - covers: response-field-reads#11-12, response-field-reads#F2-F3
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_contract_agent_lookups.py -k "consumers_and_impact_by_field or field_queries_keep_unknown"` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_contract_agent_lookups.py -k "consumers_and_impact_by_field or field_queries_keep_unknown"` @ 36c35cf

6. [x] T6 Add the `field` argument to MCP consumers and show field reads per component

   - files: @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py @ide/mcp/README.md @web/src/utils/uiMap.ts
   - covers: response-field-reads#13
   - done when: `cd ide/mcp && python3 -m unittest test_dia_mcp.ConsumersByFieldTest` passes (the `-k` form reports OK when no test matches)
   - proof: `cd ide/mcp && python3 -m unittest test_dia_mcp.ConsumersByFieldTest` @ c6a2b1c

### Phase 2: Component intelligence

Expanded 2026-12-08 at commit 143a4e1, after Phase 1 was proven. It covers PRD requirements 3–6 through the component intelligence spec.

7. [x] T7 Record Angular `@Input`, `@Output`, signal inputs and outputs, and `ng-content` slots per component

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/projects/frontend/component_interface.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: component-intelligence#1-3, component-intelligence#8, component-intelligence#F1
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k component_interface_angular` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k component_interface_angular` @ 77e6c22

8. [x] T8 Record React props and children, and Vue props, emits and slots per component

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/projects/frontend/component_interface.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: component-intelligence#4-6
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k "component_interface_react or component_interface_vue"` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k "component_interface_react or component_interface_vue"` @ 588e4ee

9. [x] T9 Report components that no route, parent component or package export reaches as unused

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: component-intelligence#9-11, component-intelligence#F2
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k unused_components` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k unused_components` @ 09e5c6d

10. [x] T10 Mark layout components and link each to the routes it wraps

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: component-intelligence#12-13
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k layout_components` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k layout_components` @ 3c75ab0

11. [x] T11 Build the UI map for Svelte and SvelteKit projects: components, routes, requests, field reads

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/projects/frontend/parsing.py @api/Python-Service/app/projects/frontend/component_interface.py @api/Python-Service/app/projects/frontend/field_reads.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: component-intelligence#7, component-intelligence#14-16, component-intelligence#F3
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k svelte` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k svelte` @ 1c4d6a1

12. [x] T12 Show inputs, outputs, slots, unused and layout facts in MCP `get_component` and `get_ui_map`

   - files: @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py @ide/mcp/README.md @web/src/utils/uiMap.ts
   - covers: component-intelligence#17-18
   - done when: `cd ide/mcp && python3 -m unittest test_dia_mcp.ComponentInterfaceTest` passes
   - proof: `cd ide/mcp && python3 -m unittest test_dia_mcp.ComponentInterfaceTest` @ 2da4549

### Phase 3: Agents and the code graph

Expanded 2026-12-08 at commit 2da4549, after Phase 2 was proven. It covers PRD requirements 14–16 through the agent reads spec.

13. [ ] T13 Add IDE routes for a project's newest quality report and one report by id

   - files: @web/src/server/ideRoutes.ts @web/tests/ideQualityRoutes.test.ts
   - covers: agent-project-reads#1-2, agent-project-reads#F1
   - done when: `cd web && npx tsx --test tests/ideQualityRoutes.test.ts` passes (a name pattern that matches nothing also reports a pass)
   - proof: —

14. [ ] T14 Add MCP tools `get_quality_report` and `get_release_gate` over the IDE routes

   - files: @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py @ide/mcp/README.md
   - covers: agent-project-reads#3-4, agent-project-reads#F1
   - done when: `cd ide/mcp && python3 -m unittest test_dia_mcp.QualityAndGateTest` passes
   - proof: —

15. [ ] T15 Rank existing routes, components, stores, services and operations for a feature description

   - files: @api/Python-Service/app/projects/frontend/service.py @api/Python-Service/app/routers/frontend.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: agent-project-reads#5-6, agent-project-reads#F3
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k existing_implementations` passes
   - proof: —

16. [ ] T16 Add the IDE route and MCP tool `find_existing_implementation`

   - files: @web/src/server/ideRoutes.ts @web/tests/ideRoutes.test.ts @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py
   - covers: agent-project-reads#7
   - done when: `cd ide/mcp && python3 -m unittest test_dia_mcp.ExistingImplementationTest` passes
   - proof: —

17. [ ] T17 Write UI map components, routes, requests and their links into the code graph

   - files: @api/Python-Service/app/inspection/graph.py @api/Python-Service/app/projects/frontend/service.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: agent-project-reads#8, agent-project-reads#F2
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k ui_map_in_graph` passes
   - proof: —

18. [ ] T18 Answer component impact from the graph: screens, requests and API operations of a changed component

   - files: @api/Python-Service/app/inspection/graph.py @api/Python-Service/app/api_contracts/service.py @web/src/server/ideRoutes.ts @ide/mcp/dia_mcp.py @api/Python-Service/app/tests/test_contract_agent_lookups.py
   - covers: agent-project-reads#9-10, agent-project-reads#F2
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_contract_agent_lookups.py -k component_impact` passes
   - proof: —

### Phase 4: CI-uploaded front-end tool reports

Covers: close-front-end-assistance-gaps requirements 7–9 (ESLint, `tsc`, axe and dependency reports; module coupling; bundle size); expand when Phase 3 is proven.

### Phase 5: Upgrades and the release gate

Covers: close-front-end-assistance-gaps requirements 10–11 (deprecated API use; front-end release-gate checks); expand when Phase 4 is proven.

### Phase 6: Tests and browser performance

Covers: close-front-end-assistance-gaps requirements 12–13 (tests and coverage per component; FCP, TTFB and a framework-neutral snippet); expand when Phase 5 is proven.

## Waiting on

- A CI step that uploads ESLint, `tsc`, axe, `npm audit`, `npm outdated` and bundle-stats reports, in each project that wants Phase 4 and 5 results (owner: each project's maintainers).
- The browser telemetry snippet's framework-neutral install lives in the `indexr-otel-library` repository (owner: that library's maintainers).

## Acceptance Criteria

- Every Phase 1 task is checked with a proof commit on the release branch it merged into.
- On skiplanner-web, a field query for a response property of `GET /api/tenant/profile/` lists fewer components than the operation-level consumers list, and every listed component's source reads the field.
- `get_api_consumers` with `field` returns readers and `fields_unknown` components through the real MCP server.

## Dependencies

- Method-level request tracing (`_CallReach`) and route hooks in @api/Python-Service/app/projects/frontend/ui_map.py, on `release.1.3.0` and later.
- Phase 4 and Phase 5 depend on the CI upload route that Phase 4 adds, authenticated by project CI tokens.