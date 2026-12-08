---
title: "Response Field Reads: Which Components Read Which Response Fields"
status: draft
tags:
  - "api"
  - "frontend"
---

## Purpose & Scope

Normative for recording which response fields of an HTTP request each front-end component reads, and for answering consumer and impact queries per field. Dependents: the contract consumer check and change impact (@api/Python-Service/app/api_contracts/conformance.py), the consumers service (@api/Python-Service/app/api_contracts/service.py), the IDE routes (@web/src/server/ideRoutes.ts), and the MCP server (@ide/mcp/dia_mcp.py).

Not covered: request bodies and query parameters (the conformance check owns them), runtime response bodies (telemetry holds none), and type inference beyond named project interfaces and type aliases.

## Surface

- UI map from `build_ui_map` in @api/Python-Service/app/projects/frontend/ui_map.py:
  - `http_calls[].response_type`: the interface or type alias named as the request's generic argument, or null.
  - `components[].field_reads`: entries `{call, path, file, line, source}`; `source` is `code`, `template` or `type`.
  - `components[].field_reads_incomplete`: request ids whose reads the extractor could not follow.
- Field path: dotted names from the response root, `[]` for an array element, for example `items[].customer.name`.
- Consumer finding code `field-unknown`; impact entry field `field_readers`.
- Query parameter `field` on `GET /contracts/projects/{project}/consumers` (@api/Python-Service/app/routers/api_contracts.py) and its IDE route; MCP argument `field` on `get_api_consumers`.

## Normative Behavior

1. WHEN code awaits, then-chains or subscribes to a request's result, the extractor MUST record each member path read from that result as a field read.
2. WHEN code destructures a request's result, the extractor MUST record each destructured key and the member reads of each bound name.
3. WHEN a read passes through axios `data` or fetch `.json()`, the extractor MUST omit that wrapper from the recorded path.
4. WHEN code indexes an array element or iterates with `map`, `forEach` or `for…of`, the extractor MUST record that segment as `[]`.
5. WHEN a function or method returns a request's result, the extractor MUST attribute reads of its return value in callers to that request.
6. WHEN a component reaches a request through `http_calls` or `via_imports`, the extractor MUST attach reads made in that component's code and template.
7. WHEN a request names a generic type argument, the extractor MUST attribute member reads of values typed with that type, in reaching components, to the request.
8. WHEN an Angular or Vue template reads a member of a component property assigned from a request's result, the extractor MUST record the read with source `template`.
9. WHEN the consumer check matches a request to an operation, the checker MUST resolve each field path against the operation's 2xx JSON response schema.
10. IF a field path names a property the response schema does not define, THEN the checker MUST report a `field-unknown` warning at the read's file and line.
11. WHEN a consumers query names a field path, the contract service MUST list the components whose reads include that path or a path below it.
12. WHEN a contract change removes or renames a response property, the impact report MUST list the components reading it under `field_readers`.
13. WHEN `get_api_consumers` receives `field`, the MCP server MUST return the reading components and their screens, and mark incomplete ones `fields_unknown`.

## Constraints & Invariants

- A component's field reads MUST reference only requests in its `http_calls` or `via_imports`.
- A field path MUST hold at most 8 segments; deeper reads are cut at 8. Rationale: bounded map size on generated clients.
- The extractor MUST NOT run a type checker or Node; types come from project interfaces and type aliases only.
- The extractor MUST bump `EXTRACTOR_VERSION` when field reads ship, so cached maps rebuild.
- A field query MUST never drop a component that reaches the operation; it lists it as reading, or as `fields_unknown`.

## Failure Behavior

1. IF a result is passed to an untraced function, spread, stored in a store, or read with a computed key, THEN the extractor MUST add the request to `field_reads_incomplete`.
2. WHEN a field query meets a component with incomplete reads for the operation, the contract service MUST list it as `fields_unknown`.
3. IF a UI map has no `field_reads`, THEN the contract service MUST answer a field query with every consumer `fields_unknown` and a note naming the extractor version.
4. IF the matched operation has no 2xx JSON response schema, THEN the checker MUST skip field resolution and count the request under coverage as unresolved.

## Conformance

An implementation conforms when it satisfies every MUST clause, invariant and failure rule above.

Given `const { data } = await http.get<User>('/api/users/1')` and `{{ data.first_name }}` in the component's template,
When the UI map is built,
Then the component's `field_reads` holds `first_name` with source `template`.

Check map (pytest in the `python_api` container; MCP with `python3 -m unittest`):
- 1-4: `tests/test_frontend_ui_map.py::test_field_reads_from_awaited_destructured_and_iterated_results`
- 5-6: `tests/test_frontend_ui_map.py::test_field_reads_follow_returned_results_into_components`
- 7-8: `tests/test_frontend_ui_map.py::test_field_reads_from_typed_values_and_templates`
- 9-10: `tests/test_contract_agent_lookups.py::test_field_paths_resolve_against_the_response_schema`
- 11-12: `tests/test_contract_agent_lookups.py::test_consumers_and_impact_by_field`
- 13: `ide/mcp/test_dia_mcp.py` `test_consumers_by_field`
- F1: `tests/test_frontend_ui_map.py::test_untraceable_reads_are_marked_incomplete`
- F2-F3: `tests/test_contract_agent_lookups.py::test_field_queries_keep_unknown_readers`
- F4: `tests/test_contract_agent_lookups.py::test_field_paths_resolve_against_the_response_schema`