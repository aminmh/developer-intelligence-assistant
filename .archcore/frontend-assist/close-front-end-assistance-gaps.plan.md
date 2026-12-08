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

1. [ ] T1 Record field reads from awaited, destructured, then-chained and iterated request results

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: response-field-reads#1-4, response-field-reads#F1
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k "field_reads_from_awaited or untraceable_reads"` passes
   - proof: —

2. [ ] T2 Carry request results returned by services and hooks into calling components

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: response-field-reads#5-6
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k field_reads_follow_returned_results` passes
   - proof: —

3. [ ] T3 Attribute reads of generic-typed values and Angular or Vue template reads to requests

   - files: @api/Python-Service/app/projects/frontend/ui_map.py @api/Python-Service/app/tests/test_frontend_ui_map.py
   - covers: response-field-reads#7-8
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_frontend_ui_map.py -k field_reads_from_typed_values` passes
   - proof: —

4. [ ] T4 Resolve field paths against 2xx response schemas and report unknown fields

   - files: @api/Python-Service/app/api_contracts/conformance.py @api/Python-Service/app/tests/test_contract_agent_lookups.py
   - covers: response-field-reads#9-10, response-field-reads#F4
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_contract_agent_lookups.py -k field_paths_resolve` passes
   - proof: —

5. [ ] T5 Filter consumers and change impact by response field, keeping untraced readers as unknown

   - files: @api/Python-Service/app/api_contracts/conformance.py @api/Python-Service/app/api_contracts/service.py @api/Python-Service/app/routers/api_contracts.py @web/src/server/ideRoutes.ts @api/Python-Service/app/tests/test_contract_agent_lookups.py
   - covers: response-field-reads#11-12, response-field-reads#F2-F3
   - done when: `docker exec -w /app python_api python -m pytest -q -p no:cacheprovider tests/test_contract_agent_lookups.py -k "consumers_and_impact_by_field or field_queries_keep_unknown"` passes
   - proof: —

6. [ ] T6 Add the `field` argument to MCP consumers and show field reads per component

   - files: @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py @ide/mcp/README.md @web/src/utils/uiMap.ts
   - covers: response-field-reads#13
   - done when: `python3 -m unittest ide/mcp/test_dia_mcp.py -k test_consumers_by_field` passes
   - proof: —

### Phase 2: Component intelligence

Covers: close-front-end-assistance-gaps requirements 3–6 (inputs, outputs and slots; unused components; layouts; Svelte); expand when Phase 1 is proven.

### Phase 3: Agents and the code graph

Covers: close-front-end-assistance-gaps requirements 14–16 (quality report and release gate through MCP; existing implementations; UI map in the code graph); expand when Phase 2 is proven.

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