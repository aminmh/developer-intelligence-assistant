---
title: "Live Screens Setup Adapts to the Environment and Proves It Works"
status: draft
tags:
  - "frontend"
  - "runtime-telemetry"
surface: behavior
---

## Purpose & Scope

Normative for how the Live screens setup fits a project it has not seen before: it reads the project's own proxy, routing and revision facts instead of assuming them, supports more front-end and back-end stacks behind one relay contract, proves the result with a check that names the failing link, and treats the session-cookie rule as a stated per-environment setting. Dependents: developers in the Live tab, coding agents using `setup_live_screens`, and the relay packages. It extends @.archcore/frontend-assist/live-screens-setup-patch.spec.md; clauses there still hold unless a clause here narrows them.

Origin: the skiplanner-web setup, where the first patch left Live empty for four reasons: the `/_indexer` proxy target assumed `localhost:8000` while the app used a Traefik tenant host; the reverse proxy routed only `/api`; the relay saw no `jwt` cookie from a front end on another origin; and the views carried no front-end tag because the revision was not written.

Not covered: what the snippet records and how the relay forwards it (the browser telemetry RFC), and the existing setup checks in @.archcore/frontend-assist/live-screens-for-front-end-projects.spec.md.

## Surface

- Builder: @api/Python-Service/app/projects/frontend/live_setup.py, `setup_changes(frontend, backend=None)`; its result gains `routing` (what it found and changed in proxy and reverse-proxy files) and `verify` (the check recipe below).
- Relay contract (any stack): `GET /_indexer/browser/script` returns the snippet with the front-end project and revision; `POST /_indexer/browser` returns `204` and forwards accepted spans to the collector.
- Setup check: `GET /api/projects/:p/screens-setup/verify?backend=<id>` and the MCP tool `verify_live_screens {project}`, returning an ordered list `[{step, state, reason, fix}]`.
- Environment settings: `INDEXER_OTEL_BROWSER_PROJECT_ID`, `INDEXER_OTEL_BROWSER_REVISION_ID`, `INDEXER_OTEL_BROWSER_SESSION_COOKIE`, and `INDEXER_OTEL_BROWSER_DEV_TRUST` (new).

## Normative Behavior

### Read the environment

1. WHEN the front end's dev-server proxy already routes `/api`, the builder MUST give `/_indexer` the same target and options.
2. WHEN the front end has no proxy target to copy, the builder MUST use the back end's address from its compose or environment files and name that source in `routing`.
3. WHEN the back end's compose or gateway files route by path prefix, the builder MUST add `/_indexer` to that rule or return the exact line to change.
4. WHEN the back end sits behind Traefik, nginx or Caddy, the builder MUST read the router's host rule and use that host in the proxy target.
5. WHEN a front-end revision is used to build the patch, the builder MUST write that revision into the back end's environment lines and tell the developer to update it after re-indexing.
6. IF a setting cannot be read from the project, THEN the builder MUST list it in `manual` with the file to edit, and MUST NOT write a guess.

### Support more stacks

7. WHEN the back end is Node, Python, Java, .NET or Go, the builder MUST offer that stack's relay adapter if one exists in the relay registry.
8. WHEN no adapter exists for the back end, the builder MUST offer the standalone relay container and say which route to point at it.
9. WHEN the front end is Next, Nuxt, Svelte, Angular, React, Vue or plain HTML, the builder MUST add the snippet tag and one `setRoute` call per navigation.
10. WHEN a stack adapter is added, it MUST pass the relay conformance cases in the check map.

### Verify the setup

11. WHEN the developer asks to verify, the verifier MUST run these steps in order and stop reporting a step as done after the first failure: script reachable, relay accepts a test view, view stored, view tagged with the front end, cookie rule met.
12. WHEN the script URL returns `404` with a gateway body, the verifier MUST report that no route reaches the back end and name the routing file.
13. WHEN a stored view carries no front-end tag, the verifier MUST report the missing project or revision setting by name.
14. WHEN views reach the relay but none are stored, the verifier MUST report the session-cookie rule as the cause.
15. WHEN a step fails, the verifier MUST return one fix sentence for that step and MUST NOT list fixes for later steps.

### Make the cookie rule explicit

16. WHEN the front end runs on another origin than the back end, the builder MUST say that the relay drops views without the session cookie.
17. WHERE `INDEXER_OTEL_BROWSER_DEV_TRUST` is set, the relay MUST accept same-origin views without the session cookie.
18. WHEN the relay starts with `INDEXER_OTEL_BROWSER_DEV_TRUST` set and a production environment, the relay MUST ignore the setting and log one warning.
19. WHEN the builder writes the dev trust setting, it MUST write it only to the local environment file, never to an example file.

## Constraints & Invariants

- The builder MUST NOT write `.env`, secrets or the cookie of a real user, and MUST NOT add a cookie header to a committed proxy file.
- The verifier MUST send only the test view it generates, and that view MUST be marked so Live shows it as a test.
- A relay MUST answer `204` for every `POST`, so a caller learns nothing about why a view was dropped; the verifier reads the stored result instead.
- Generated code MUST be built from validated project IDs and addresses read from the two projects only.

## Failure Behavior

1. IF the back end's routing files are unreadable, THEN the builder MUST leave the proxy target unchanged and add a manual step naming the file.
2. IF the collector is unreachable, THEN the verifier MUST report the relay-to-collector step as failed and name `OTEL_EXPORTER_OTLP_ENDPOINT`.
3. IF the front end is not indexed, THEN the builder MUST refuse to write the revision setting and say to index it first.

## Conformance

An implementation conforms when it satisfies every MUST clause, invariant and failure rule above.

Given a front end whose `proxy.conf.json` routes `/api` to `https://tenant.example.localhost` and a back end whose Traefik rule matches only `/api`,
When the developer builds the setup and runs the verifier,
Then `/_indexer` uses the tenant target with the same options, the verifier names the Traefik rule when the script returns `404`, and a view reaches Live tagged with the front end.

Check map (pytest in the `python_api` container; relay adapters with their own package tests):
- 1-6, F1, F3: `tests/test_live_setup.py` `reads_environment`
- 7-10: relay conformance cases in each adapter package
- 11-15, F2: `tests/test_live_setup_verify.py`
- 16-19: relay package tests `dev_trust`
