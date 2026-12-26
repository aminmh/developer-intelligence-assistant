---
title: "DIA Stays One Codebase with Optional Modules over a Shared Core"
status: draft
tags:
  - "api"
  - "frontend"
  - "installation"
  - "modules"
---

## Context

The Enabling/Platform team reviewed DIA on 2026-12-13 and found it hard to maintain because many tools sit in one place; they suggested splitting it into separate tools. Three observations from that review shape this decision:

- **Running cost.** Every install runs the whole stack: python-api, web, Neo4j, Qdrant, MinIO, tusd and Keycloak, plus the Runtime Collector and ClickHouse on full startup. Idle memory is about 1.7 GiB, Keycloak alone about 490 MiB (@.archcore/installation/local-mode-fits-an-8-gb-machine-with-hosted-models.adr.md). A team that wants only the release gate still runs and upgrades all of it.
- **Two audiences.** Runtime, UI map, Database schema and Chat serve developers. Assessment, Regression and the Release gate serve the team that sets rules. Several features have both a developer side and a team side; roles already separate them in code (IDE tokens read the gate but cannot accept findings; operators accept and record baselines in browser sessions, @.archcore/release/implement-release-readiness-gate.plan.md).
- **Shared core.** Most features read the same indexed revision: the release gate reads the regression check, which reads change impact over the code graph; contract impact walks the graph; chat retrieves from the vectors and the graph. Splitting by feature would either duplicate indexing in each tool or put one index behind a network API.

Seams for this already exist: the installer's `optional` components (`outline`, `drawio`), `just up-lite` with an external OIDC provider, the remote analyzer worker, remote Runtime ClickHouse, the agent-tool catalog, and the dependency rules in @docs/architecture.md (top-down imports, honest absence, best-effort ancillary services). The organization platform plan put microservices per bounded context and Kubernetes out of scope on 2026-11-27 (@.archcore/platform/organization-platform-later.plan.md).

## Decision

- **One repository, one image per service, as today.** Features become **modules** of that codebase, not separate products or services.
- **A core that is always on:** projects, uploads, indexing and revisions, the code graph and vector stores, sign-in and project membership. The core never imports a module.
- **One manifest** (@api/Python-Service/app/config/modules.yml) declares each module: its containers, required and optional settings, routers, web views, agent tools, audience (`developer`, `team` or `both`) and the modules it requires. API, web, installer and agent-tool catalog all read this one list.
- **A module may read another only when it is on.** The manifest's `uses` lists the exact files it may read, and they are imported inside functions only. `uses` never switches a module on, and two modules may use each other. When the other module is off, the reader says so. The user chose this on 2026-12-25.
- **A deployment chooses its modules** with `DIA_MODULES` (module names or the bundles `developer`, `team`, `all`). Unset means `all`, so existing installs do not change. A bundle holds every module for its audience or for both; `runtime`, the only module with containers of its own, comes only with `all` or by name. The user chose this on 2026-12-26.
- **Containers follow the choice.** Compose profiles start only the core's containers and the enabled modules' containers. The bundled Keycloak is a profile too: skipped when an external OIDC issuer is configured.
- **Routes, views and tools follow the choice.** The API mounts only enabled modules' routers; the web app shows every enabled module's views to every project member, as today; the agent offers only enabled modules' tools.
- **Honest absence for modules.** `GET /api/modules` lists every module as enabled, disabled or degraded, with a reason. A call to a disabled module's endpoint answers `module_disabled`, never an empty success; a CI release-gate step therefore reads `incomplete`, never `pass`.
- **Team results reach developers read-only.** When team modules are on, developers see gate outcomes and findings for their own commits (in DIA and the IDE); accepting findings and recording baselines stay with operators.

## Alternatives

- **Separate tools, one repository or service per feature.** What the review suggested. Rejected: indexing is shared, so each tool would either re-index (more cost) or call a shared index over the network (a distributed system to version and operate). Total maintenance grows; it only moves between teams.
- **Microservices per bounded context.** Already out of scope (2026-11-27). Rejected for the same reasons, and the current package rules already allow extracting one module later if a team, release cadence or security boundary requires it.
- **Kubernetes and a Helm chart now.** Deferred: packaging, not architecture. When a team asks for it, each manifest module becomes a chart value; the runtime module would need a Kubernetes-API equivalent of the Docker proxy.
- **`uses` by whole module.** About 27 short entries instead of about 45. Rejected: once a module is listed, any of its files can be imported, so links grow unnoticed.
- **No direct links between modules.** Every link becomes a registration in `main.py`. Rejected: about 50 more registrations, and code that is harder to follow.
- **Keep the single stack and only document it better.** Rejected: it does not address running cost or the two audiences the review raised.

## Consequences

- Route families defined in @api/Python-Service/app/main.py (chat and others) must move into routers before they can be mounted per module.
- The web sidebar in @web/src/App.vue is built from `GET /api/modules` instead of a fixed list.
- The installer gains a module or bundle choice; each module brings its own setup and verification probes, run only when it is enabled.
- Turning a module off keeps its data; nothing is migrated or deleted.
- Tests must cover several combinations (at least `all`, `developer`, `team`, and `release-gate` alone), and an import check enforces module boundaries.
- Enforced module boundaries, not a smaller footprint, are the answer to "hard to maintain": the core imports no module, and the import check (@api/Python-Service/app/tests/test_module_boundaries.py) fails on any link the manifest does not declare. The user put boundaries first on 2026-12-25, because `just up-lite` already starts only the containers a release-gate-only deployment needs.
- Not decided here: exposing module evidence to coding agents over MCP, and the organization platform (multi-tenant, control and data planes). Both build on the manifest.
