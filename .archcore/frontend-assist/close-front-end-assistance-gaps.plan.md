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

13. [x] T13 Add IDE routes for a project's newest quality report and one report by id

   - files: @web/src/server/ideRoutes.ts @web/tests/ideQualityRoutes.test.ts @web/tests/ideHarness.ts
   - covers: agent-project-reads#1-2, agent-project-reads#F1
   - done when: `cd web && npx tsx --test tests/ideQualityRoutes.test.ts` passes (a name pattern that matches nothing also reports a pass)
   - proof: `cd web && npx tsx --test tests/ideQualityRoutes.test.ts` @ 5368a13

14. [x] T14 Add MCP tools `get_quality_report` and `get_release_gate` over the IDE routes

   - files: @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py @ide/mcp/README.md
   - covers: agent-project-reads#3-4, agent-project-reads#F1
   - done when: `cd ide/mcp && python3 -m unittest test_dia_mcp.QualityAndGateTest` passes
   - proof: `cd ide/mcp && python3 -m unittest test_dia_mcp.QualityAndGateTest` @ bcd5b5b

15. [x] T15 Rank existing routes, components, stores, services and operations for a feature description

   - files: @api/Python-Service/app/projects/frontend/service.py @api/Python-Service/app/routers/frontend.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: agent-project-reads#5-6, agent-project-reads#F3
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k existing_implementations` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k existing_implementations` @ 994f500

16. [x] T16 Add the IDE route and MCP tool `find_existing_implementation`

   - files: @web/src/server/ideRoutes.ts @web/tests/ideExistingRoutes.test.ts @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py
   - covers: agent-project-reads#7
   - done when: `cd ide/mcp && python3 -m unittest test_dia_mcp.ExistingImplementationTest` passes
   - proof: `cd ide/mcp && python3 -m unittest test_dia_mcp.ExistingImplementationTest` @ f7e1bfe

17. [x] T17 Write UI map components, routes, requests and their links into the code graph

   - files: @api/Python-Service/app/inspection/graph.py @api/Python-Service/app/projects/frontend/service.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: agent-project-reads#8, agent-project-reads#F2
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k ui_map_in_graph` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k ui_map_in_graph` @ 73f300c

18. [x] T18 Answer component impact from the graph: screens, requests and API operations of a changed component

   - files: @api/Python-Service/app/inspection/graph.py @api/Python-Service/app/api_contracts/service.py @api/Python-Service/app/routers/api_contracts.py @web/src/server/ideRoutes.ts @web/tests/ideImpactRoutes.test.ts @ide/mcp/dia_mcp.py @api/Python-Service/app/tests/test_contract_agent_lookups.py
   - covers: agent-project-reads#9-10, agent-project-reads#F2
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_contract_agent_lookups.py -k component_impact` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_contract_agent_lookups.py -k component_impact` @ 588a40a

### Phase 4: CI-uploaded front-end tool reports

Expanded 2026-12-08 at commit 588a40a, after Phase 3 was proven. It covers PRD requirements 7–9 under the CI-upload decision, through the front-end tool reports spec.

19. [x] T19 Accept CI uploads of ESLint, `tsc`, axe, `npm audit`, `npm outdated` and bundle-stats reports per commit

   - files: @web/src/server/ideRoutes.ts @web/tests/ideToolReportRoutes.test.ts
   - covers: frontend-tool-reports#1, frontend-tool-reports#F2, frontend-tool-reports#F4
   - done when: `cd web && npx tsx --test tests/ideToolReportRoutes.test.ts` passes
   - proof: `cd web && npx tsx --test tests/ideToolReportRoutes.test.ts` @ dd325cf

20. [x] T20 Parse each report kind and store it beside the revision of its commit

   - files: @api/Python-Service/app/code_quality/frontend_reports.py @api/Python-Service/app/code_quality/http.py @api/Python-Service/app/tests/test_frontend_reports.py
   - covers: frontend-tool-reports#2-3, frontend-tool-reports#8, frontend-tool-reports#F1
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_reports.py -k parse_and_store` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_reports.py -k parse_and_store` @ a48e5b3

21. [x] T21 Add uploaded lint, type, accessibility and dependency findings to the front-end checks

   - files: @api/Python-Service/app/code_quality/frontend_checks.py @api/Python-Service/app/projects/frontend/service.py @api/Python-Service/app/tests/test_frontend_reports.py
   - covers: frontend-tool-reports#4-6
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_reports.py -k checks_include_uploads` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_reports.py -k checks_include_uploads` @ 8d5f246

22. [x] T22 Measure front-end module coupling: fan-in, fan-out and import cycles from the UI map

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: frontend-tool-reports#7
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k module_coupling` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k module_coupling` @ 11eceb0

23. [x] T23 Report bundle size per chunk and its growth between two revisions

   - files: @api/Python-Service/app/code_quality/frontend_reports.py @api/Python-Service/app/tests/test_frontend_reports.py
   - covers: frontend-tool-reports#9-10, frontend-tool-reports#F3
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_reports.py -k bundle_growth` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_reports.py -k bundle_growth` @ 52df587

24. [x] T24 Add the report upload step to the release-gate GitHub Action and GitLab template

   - files: @ide/ci/release-gate/action.yml @ide/ci/release-gate/gitlab-ci.yml @ide/ci/release-gate/release-gate.sh @ide/ci/release-gate/test_release_gate_step.py @ide/ci/release-gate/README.md
   - covers: frontend-tool-reports#11
   - done when: `cd ide/ci/release-gate && python3 -m unittest test_release_gate_step.ToolReportUploadTest` passes
   - proof: `cd ide/ci/release-gate && python3 -m unittest test_release_gate_step.ToolReportUploadTest` @ 5eb9743

### Phase 5: Upgrades and the release gate

Expanded 2026-12-09 at commit 5eb9743, after Phase 4 was proven. It covers PRD requirements 10–11 through the front-end release checks spec.

25. [x] T25 Detect deprecated Angular, React, Vue and RxJS API use in front-end source

   - files: @api/Python-Service/app/code_quality/frontend_checks.py @api/Python-Service/app/tests/test_frontend_checks.py
   - covers: frontend-release-checks#1
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_checks.py -k deprecated_apis` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_checks.py -k deprecated_apis` @ 15d28f2

26. [x] T26 Compute front-end release facts between base and candidate commits

   - files: @api/Python-Service/app/regression/frontend_release.py @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/code_quality/frontend_reports.py @api/Python-Service/app/tests/test_frontend_release.py
   - covers: frontend-release-checks#2-8
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_release.py -k release_facts` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_release.py -k release_facts` @ 6d9b5ae

27. [x] T27 Add the front-end release facts to the regression check report

   - files: @api/Python-Service/app/regression/service.py @api/Python-Service/app/tests/test_frontend_release.py @api/Python-Service/app/tests/test_regression_check.py
   - covers: frontend-release-checks#9, frontend-release-checks#F1-F2
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_release.py -k regression_report_has_frontend` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_release.py -k regression_report_has_frontend` @ 7f1c274

28. [x] T28 Turn front-end release facts into release gate findings with their effects

   - files: @api/Python-Service/app/release/gate.py @api/Python-Service/app/tests/test_release_gate.py @api/Python-Service/app/tests/test_regression_boundaries.py @api/Python-Service/app/tests/test_regression_verification.py
   - covers: frontend-release-checks#10-11, frontend-release-checks#F3
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_release_gate.py -k frontend_findings` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_release_gate.py -k frontend_findings` @ 5d3db62

29. [x] T29 Show front-end gate findings and deprecated APIs in the gate panel and MCP

   - files: @web/src/components/release/ReleaseGate.vue @web/src/utils/releaseGate.ts @web/tests/releaseGate.test.ts @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py
   - covers: frontend-release-checks#12
   - done when: `cd ide/mcp && python3 -m unittest test_dia_mcp.FrontendGateTest` passes
   - proof: `cd ide/mcp && python3 -m unittest test_dia_mcp.FrontendGateTest` @ f1a9510

### Phase 6: Tests and browser performance

Expanded 2026-12-09 at commit f1a9510, after Phase 5 was proven. It covers PRD requirements 12–13. Write the Phase 6 spec (tests and coverage per component, FCP and TTFB per screen) before T30 starts, then fill in each task's `covers` line from it. The snippet changes themselves live in the `indexr-otel-library` repository (see Waiting on for their branch).

30. [x] T30 Link front-end test files to the components they import or render

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: frontend-tests-and-vitals#1-2
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k component_tests` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k component_tests` @ 7fe6141

31. [x] T31 Accept JavaScript coverage uploads: lcov, Istanbul `coverage-summary.json` and Cobertura XML

   - files: @api/Python-Service/app/code_quality/frontend_reports.py @web/src/server/ideRoutes.ts @api/Python-Service/app/tests/test_frontend_reports.py @ide/ci/release-gate/release-gate.sh @ide/ci/release-gate/action.yml @ide/ci/release-gate/gitlab-ci.yml @ide/ci/release-gate/README.md @ide/ci/release-gate/test_release_gate_step.py
   - covers: frontend-tests-and-vitals#3, frontend-tests-and-vitals#F1
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_reports.py -k coverage_reports` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_reports.py -k coverage_reports` @ 2aa68d3

32. [x] T32 Show each component's tests and line coverage in the UI map service and MCP `get_component`

   - files: @api/Python-Service/app/projects/frontend/service.py @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py @api/Python-Service/app/tests/test_frontend_reports.py
   - covers: frontend-tests-and-vitals#4-6
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_reports.py -k component_coverage` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_reports.py -k component_coverage` @ 245800c

33. [x] T33 Store FCP and TTFB from browser page spans and report their p75 per screen

   - files: @api/Python-Service/app/telemetry/browser.py @api/Python-Service/app/tests/test_browser_screens.py @api/telemetry-dev/collector-runtime.yaml
   - covers: frontend-tests-and-vitals#7, frontend-tests-and-vitals#F2
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_browser_screens.py -k fcp_and_ttfb` passes
   - proof: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_browser_screens.py -k fcp_and_ttfb` @ 40852d9

34. [x] T34 Show FCP and TTFB per screen in the UI map view

   - files: @web/src/components/UiMapView.vue @web/src/utils/uiMap.ts @web/tests/uiMapVitals.test.ts
   - covers: frontend-tests-and-vitals#8
   - done when: `cd web && npx tsx --test tests/uiMapVitals.test.ts` passes (a new file, so the check fails before the change)
   - proof: `cd web && npx tsx --test tests/uiMapVitals.test.ts` @ ff7bf43

## Waiting on

- A CI step that uploads ESLint, `tsc`, axe, `npm audit`, `npm outdated` and bundle-stats reports, in each project that wants Phase 4 and 5 results (owner: each project's maintainers).
- The browser snippet changes (FCP and TTFB, and `BrowserEndpoint` for installs without Laravel) are on branch `feature/browser-vitals-neutral-install` of the `indexr-otel-library` repository (commits f5c8382, c53d62a), not yet merged or released. Applications report FCP and TTFB once they run a library release that contains them (owner: that library's maintainers).

## Acceptance Criteria

- Every Phase 1 task is checked with a proof commit on the release branch it merged into.
- On skiplanner-web, a field query for a response property of `GET /api/tenant/profile/` lists fewer components than the operation-level consumers list, and every listed component's source reads the field.
- `get_api_consumers` with `field` returns readers and `fields_unknown` components through the real MCP server.

## Dependencies

- Method-level request tracing (`_CallReach`) and route hooks in @api/Python-Service/app/projects/frontend/ui_map.py, on `release.1.3.0` and later.
- Phase 4 and Phase 5 depend on the CI upload route that Phase 4 adds, authenticated by project CI tokens.