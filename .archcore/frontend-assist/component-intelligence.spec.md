---
title: "Component Intelligence: Interfaces, Unused Components, Layouts and Svelte"
status: draft
tags:
  - "frontend"
---

## Purpose & Scope

Normative for what the UI map records about each component beyond its requests: its interface (inputs, outputs, slots), whether anything uses it, whether it is a layout and which routes it wraps, and the same facts for Svelte and SvelteKit projects. Dependents: the MCP server (@ide/mcp/dia_mcp.py), the UI map view (@web/src/utils/uiMap.ts), and coding agents answering "what breaks if I change this component".

Not covered: prop types beyond the annotation text, runtime-registered components, design-system discovery (out of scope by the user's choice).

## Surface

- `components[]` from `build_ui_map` in @api/Python-Service/app/projects/ui_source/ui_map.py gains:
  - `inputs`: `{name, required, type}`; `outputs`: names; `slots`: names, `default` for an unnamed slot; `inputs_complete`: bool.
  - `unused`: true when nothing reaches the component; `layout`: true; `layout_of`: route paths the layout wraps.
- `routes[]` gains `layouts`: ids of the layout components above the route.
- `framework` gains the value `svelte`; Svelte files parse through @api/Python-Service/app/projects/ui_source/parsing.py.
- Top-level `unused_note` when dynamic component loading makes `unused` a candidate list.
- MCP `get_component` and `get_ui_map` output (@ide/mcp/dia_mcp.py).

## Normative Behavior

1. WHEN an Angular component declares `@Input`, `input()`, `input.required()` or `model()`, the extractor MUST list it under `inputs` by public name.
2. WHEN an Angular component declares `@Output`, `output()` or `model()`, the extractor MUST list it under `outputs`; `model()` adds `<name>Change`.
3. WHEN a template holds `<ng-content>` or `<slot>`, the extractor MUST list its `select` or `name` under `slots`, or `default`.
4. WHEN a React component destructures its first parameter or types it with a project interface, the extractor MUST list those keys under `inputs`.
5. WHEN a React input is named `on` plus a capital letter, the extractor MUST list it under `outputs`; `children` MUST become slot `default`.
6. WHEN a Vue component declares `defineProps`, `defineEmits`, `props` or `emits`, the extractor MUST list them under `inputs` and `outputs`.
7. WHEN a Svelte component declares `export let`, destructures `$props()`, or calls `dispatch('name')`, the extractor MUST list them under `inputs` and `outputs`.
8. WHEN an input uses `input.required()`, `required: true`, or a non-optional type without a default, the extractor MUST mark it `required`.
9. WHEN no route, component template or code reference reaches a component, the extractor MUST mark it `unused`.
10. The extractor MUST NOT count NgModule `declarations`, `imports` or `exports` entries as uses.
11. WHEN a published package's entry exports a component, or it is the bootstrapped root, the extractor MUST NOT mark it `unused`.
12. WHEN a component renders `router-outlet`, `RouterView`, `router-view` or `Outlet`, or is a framework layout file, the extractor MUST mark it `layout`.
13. WHEN a layout renders a route with children, or sits above file-based routes, the extractor MUST list those routes under `layout_of`.
14. WHEN a package depends on `svelte` or `@sveltejs/kit`, the extractor MUST build the UI map with framework `svelte`.
15. WHEN a SvelteKit project holds `src/routes/**/+page.svelte`, the extractor MUST list each as a route and each `+layout.svelte` as a layout.
16. WHEN Svelte markup uses an imported capitalised tag, the extractor MUST record it under `uses`, and follow requests and field reads like other frameworks.
17. WHEN `get_component` answers, the MCP server MUST include `inputs`, `outputs`, `slots`, `unused`, `layout` and `layout_of`.
18. WHEN `get_ui_map` answers, the MCP server MUST report the unused count and list unused components under `unused_components`.

## Constraints & Invariants

- A component MUST carry `inputs`, `outputs` and `slots` as lists, empty when none were found.
- `unused` MUST be computed from the whole map; a component reached only from another unused component stays used. Rationale: one pass, no cascading guesses.
- [assumption] A package is published when its `package.json` is not `"private": true` and declares `main`, `module` or `exports`.
- [assumption] React `on*` props are outputs; React has no separate event declaration.

## Failure Behavior

1. IF props come from a spread of an imported object or computed keys, THEN the extractor MUST set `inputs_complete` false.
2. IF the source loads components dynamically by name or variable, THEN the extractor MUST set `unused_note` naming the files that do.
3. IF a `.svelte` file cannot be parsed, THEN the extractor MUST count it with the unparsed files and keep its route.

## Conformance

An implementation conforms when it satisfies every MUST clause, invariant and failure rule above.

Given `@Input({ required: true }) order!: Order` and `@Output() saved = new EventEmitter<Order>()`,
When the UI map is built,
Then `inputs` holds `order` marked required and `outputs` holds `saved`.

Check map (pytest in the `python_api` container; MCP with `python3 -m unittest`):
- 1-3, 8, F1: `tests/test_frontend_ui_map.py` `component_interface_angular`
- 4-6: `tests/test_frontend_ui_map.py` `component_interface_react`, `component_interface_vue`
- 9-11, F2: `tests/test_frontend_ui_map.py` `unused_components`
- 12-13: `tests/test_frontend_ui_map.py` `layout_components`
- 7, 14-16, F3: `tests/test_frontend_ui_map.py` `svelte`
- 17-18: `ide/mcp/test_dia_mcp.py` `ComponentInterfaceTest`

## Clarifications

- 2026-12-08: the user said "start phase 2" without choosing the unused-component rule or React events; both were delegated and are marked `[assumption]` above.