---
title: "Live Setup Covers More Gateways, Front Ends and Back-End Stacks"
status: draft
tags:
  - "api"
  - "frontend"
---

## Goal

Close the gaps left after the first implementation of @.archcore/frontend-assist/live-screens-setup-adapts-to-the-environment.spec.md (PRs 110-115): gateways and front ends the generator only explains, and back ends with no relay at all. Success: for a project in one of the listed stacks, "Set it up automatically" produces a patch that works, or a manual step that names the exact file and line, and "Test the setup" reaches the stored-view step.

Evidence of the gaps: the generator edits only Traefik rules, Angular, Vue, React, Svelte Kit, Next (app router), Nuxt and plain HTML; nginx, Caddy, Apache, Next's pages router and dev-server routing are manual steps; Solid, Preact, Lit and Astro get a "not covered" note; only PHP back ends have a relay (@api/Python-Service/app/projects/frontend/live_setup.py).

## Tasks

### Phase 1: Small gaps in this repository

1. [ ] T1 Edit nginx and Caddy configs that route /api so they also route /_indexer

   - files: @api/Python-Service/app/projects/frontend/live_setup.py, @api/Python-Service/app/tests/test_live_setup.py
   - covers: live-screens-setup-adapts-to-the-environment.spec#3
   - done when: test_live_setup.py nginx and Caddy cases produce a diff, and a second run changes nothing
   - proof: —

2. [ ] T2 Edit Apache ProxyPass rules and Kubernetes ingress paths that route /api

   - files: @api/Python-Service/app/projects/frontend/live_setup.py, @api/Python-Service/app/tests/test_live_setup.py
   - covers: live-screens-setup-adapts-to-the-environment.spec#3
   - done when: test_live_setup.py Apache and ingress cases produce a diff, and a rerun is empty
   - proof: —

3. [ ] T3 Read the host from nginx server_name, Caddy site address and ingress host into routing

   - files: @api/Python-Service/app/projects/frontend/live_setup.py
   - covers: live-screens-setup-adapts-to-the-environment.spec#4
   - done when: test_live_setup.py asserts routing target equals the host named in each file kind
   - proof: —

4. [ ] T4 Add rewrites() to next.config and a _app.tsx hook for the Next pages router

   - files: @api/Python-Service/app/projects/frontend/live_setup.py, @api/Python-Service/app/tests/test_live_setup.py
   - covers: live-screens-setup-adapts-to-the-environment.spec#9
   - done when: test_live_setup.py next pages case diff holds setRoute and a rewrite for /_indexer
   - proof: —

5. [ ] T5 Add Solid, Preact and Lit front ends beside Vue and React

   - files: @api/Python-Service/app/projects/frontend/live_setup.py, @api/Python-Service/app/tests/test_live_setup.py
   - covers: live-screens-setup-adapts-to-the-environment.spec#9
   - done when: test_live_setup.py asserts the snippet tag and a setRoute call for each framework
   - proof: —

6. [ ] T6 Add Astro with the snippet in its layout and a navigation event hook

   - files: @api/Python-Service/app/projects/frontend/live_setup.py, @api/Python-Service/app/tests/test_live_setup.py
   - covers: live-screens-setup-adapts-to-the-environment.spec#9
   - done when: test_live_setup.py astro case diff holds the snippet tag and an astro:page-load handler
   - proof: —

7. [ ] T7 Run the setup on three real repositories and turn each manual step into a fixture

   - files: @api/Python-Service/app/tests/test_live_setup.py
   - covers: none
   - done when: three new fixtures copied from real layouts pass in test_live_setup.py
   - proof: —

### Phase 2: Standalone relay container

Covers: live-screens-setup-adapts-to-the-environment.spec#8; expand when Phase 1 is proven.

### Phase 3: Per-stack relay adapters and conformance

Covers: live-screens-setup-adapts-to-the-environment.spec#7, #10; expand when Phase 2 is proven.

## Acceptance Criteria

1. A project routed through nginx, Caddy, Apache or Kubernetes ingress gets /_indexer routed by the generated patch, or a manual step naming the file and the line to add.
2. Solid, Preact, Lit, Astro and Next pages router front ends get the snippet and a setRoute call per navigation.
3. A back end in Node, Python, Java, .NET or Go reaches the stored-view step of Test the setup, through the standalone relay or a stack adapter.
4. Every new gateway, front end and adapter has a fixture test, and the relay passes one shared conformance suite.

## Dependencies

- The standalone relay cannot see the application's session, so its cookie rule needs a decision first: a configured cookie name, a shared secret, or a signed token from the back end. Record it as an rfc before Phase 2 expands.
- Dev trust (clauses 17-18) needs the relay package patch released in the otel-core repository; the standalone relay and every adapter implement the same rule.
- Phase 3 adapters live in their own repositories and need a release process per language.

## Waiting on

- The cookie rule decision for the standalone relay (owner: project maintainer).
- A release of the otel-core package carrying INDEXER_OTEL_BROWSER_DEV_TRUST (owner: otel-core package maintainer).
- Merge of PRs 110-115 so the generator in production matches the tested code (owner: project maintainer).
