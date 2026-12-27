---
title: "Close the Remaining Front-End Assistance Gaps"
status: draft
tags:
  - "api"
  - "frontend"
---

## Vision

Developer Assistant answers the front-end questions a developer or coding agent asks before and after a change: which screens read this response field, what this component takes and emits, whether this release grows the bundle or adds a vulnerable package. The answers come from the indexed code, the API contract, CI-uploaded tool reports, and runtime telemetry, for Angular, React, Vue and Svelte.

## Problem Statement

On 2026-12-07 the product was compared with a ten-area list of front-end assistant capabilities. Two areas were covered (API integration, change impact); eight were partial. The MCP project-knowledge tools, method-level consumers and route-hook screens have since closed most of the coding-agent area.

Front-end developers and the coding agents they direct still carry these gaps:

- A back-end developer renaming `user.first_name` learns which front ends call the operation, not which screens read that field, so every consumer is reviewed by hand.
- Component inputs, outputs and slots, unused components, and layouts are not recorded, so "what breaks if I change this component" stops at the HTTP layer.
- Quality, upgrade and release checks for front ends rest on in-process pattern rules: no ESLint or `tsc` findings, no axe results, no dependency health, no bundle size.
- Front-end tests are not linked to components, and browser telemetry lacks FCP and TTFB and installs only through the Laravel package.
- Agents cannot read the quality report or the release gate through MCP, or ask where an existing implementation of something lives.

## Goals and Success Metrics

- Field precision: on skiplanner-web, for 20 hand-labelled response fields, the components reported as reading each field include every true reader and at most 10% others. [assumption]
- Impact precision: a schema change that removes one response field lists only the components that read it, against every component that calls the operation today.
- Gap closure: each of the ten areas is covered or carries a recorded exclusion, against 2 of 10 covered on 2026-12-07.
- Agent reach: a coding agent answers the ten areas' questions through MCP without a direct API call. [assumption]

## Requirements

1. A developer can list the components and screens that read a given response field of an operation.
2. Change impact for a removed or renamed response field names only the components and screens that read it.
3. The UI map records each component's inputs, outputs and slots for Angular, React and Vue.
4. Components that no route, parent component or package export reaches are reported as unused.
5. Layout components are identified and linked to the routes they wrap.
6. Svelte projects get the same UI map, contract checks and consumers as Angular, React and Vue projects.
7. Front-end quality includes ESLint and `tsc` findings, axe accessibility results, and dependency health from CI-uploaded reports.
8. Coupling between front-end modules is measured as fan-in, fan-out and import cycles.
9. Bundle size per chunk, and its growth between two revisions, is reported from CI-uploaded build stats.
10. Use of deprecated framework and library APIs in front-end code is reported for upgrade planning.
11. Agent change verification and the improvement plan report front-end bundle growth, added or removed environment variables, route and guard changes, and new vulnerable packages.
12. Front-end tests are linked to the components they cover, and uploaded JavaScript coverage is shown per component.
13. Browser telemetry reports FCP and TTFB and installs on a front end without the Laravel package.
14. A coding agent can read the quality report through MCP. (Reading the release gate was dropped with it on 2026-12-27: @.archcore/release/release-gate-is-removed.adr.md.)
15. A developer or agent describing a feature gets the existing routes, components, stores and services that already implement related behavior.
16. Impact from a changed component reaches its screens and API operations in one code-graph query.

## Out of Scope

- AI-written front-end tests (excluded by the user on 2026-12-08).
- Detection of unnecessary re-renders and memory leaks (excluded by the user on 2026-12-08).
- Design-system discovery and duplicate-component detection (excluded by the user on 2026-12-08).
- Running Node or installing project dependencies inside Developer Assistant.

## Falsification

Threshold: fewer than 70% of hand-labelled field readers found, on 20 fields
Segment: back-end developers changing a response schema of a front-end-consumed API
Behavior: they still review every consumer component by hand before merging a field change
Timeframe: 30 days after field reads ship

## Clarifications

- 2026-12-08: the user chose response-field reads as the first phase.
- 2026-12-08: the user excluded AI-written tests, re-render and leak detection, and design-system discovery.
- 2026-12-08: the user chose CI uploads as the source of Node tool results over running tools in the analyzer worker.