---
title: "Optional Modules over a Shared Core"
status: draft
tags:
  - "api"
  - "frontend"
  - "installation"
  - "modules"
---

## Purpose & Scope

Let one DIA install run a chosen set of feature modules over an always-on core, so a deployment starts only the containers, routes, views and agent tools it needs, and shows each audience its own screens. Decision: @.archcore/modules/one-codebase-optional-modules-over-shared-core.adr.md.

Excluded: splitting the repository or services, Kubernetes packaging, the multi-tenant organization platform, and exposing modules to coding agents over MCP.

## Surface

- @api/Python-Service/app/config/modules.yml: the module manifest. It lists each module's files, entry file, purpose (one sentence), audience, `requires`, `uses`, `views` (the web app's pages, as `tab` or `tab/panel` of the address) and `settings` (required or optional, with the features that need each). `uses` lists, for each other module, the exact files this module may read when that module is on.
- @api/Python-Service/app/modules/registry.py: loads the manifest, resolves `DIA_MODULES`, and tells a reader why a module it `uses` does not run (`why_off`, `require_on`).
- @api/Python-Service/app/modules/startup.py: starts each enabled module from its entry file, which adds its routes, agent tools, hooks and timed work. The part of an entry file that keeps stored data right runs for every module.
- @api/Python-Service/app/modules/http.py: `GET /modules` (`GET /api/modules` in the web app). Each module has `name`, `title`, `purpose`, `audience`, `requires`, `status`, `reason` (`not_selected`, `failed_to_load`, `requires_failed`, `unhealthy`, `setting_missing`), `detail` (text for people, with the container's name), `views` and `settings`. Each setting has `name`, `title`, `required`, `set_in` (`install`, `project`, `web`), `features`, `configured` and `reason`. `configured` is null when the module does not run, or when the API cannot check the setting for the whole install. A missing required setting makes the module `degraded`; a missing optional one leaves it `enabled`, with only that setting's features unavailable.
- Clause 27 in answers: a part that already had a status or reason uses it. These fields are added only while a module is off: `coverage.modules_off` (re-entry brief), `refs_off` (handoff draft), `dropped_reason` (work-log entry), `business_rules_off` (chat answer), `errors_reported_reason` (rule health), `live.browser.page_sources_off` (assessment report), `contracts_off` (regression report), `sentry.reason` (change impact and regression reports).
- @api/Python-Service/app/main.py: serves the core, calls `start_modules` and mounts `GET /modules`.
- @web/server.ts and @web/src/server/: proxy `GET /api/modules`; answer `module_disabled` for disabled modules, IDE and CI routes included. Each web route names its module where it is registered; the check runs after sign-in or the token check. The answer holds `code`, `module`, `title` and `detail`.
- @web/src/App.vue: builds navigation from `GET /api/modules`. The built-in list gives only labels, icons and order.
- Settings, section Modules (`config/modules`): the page of clause 9.
- @ide/ci/release-gate/release-gate.sh: the CI step of clauses 5 and 28.
- @api/docker-compose.yml plus an overlay: Compose profiles per module.
- @scripts/modules.py (new), @justfile (`up-modules`), @scripts/installer/config.py (`modules` choice): plan and start a selection.
- @scripts/installer/cli.py: asks what the install is for and shows the resulting selection in the existing review step.

Module catalog. Modules, audiences and `requires` match the manifest; the other columns are the target:

| Module | Audience | Requires | Own containers | Needs | Optional |
|---|---|---|---|---|---|
| `core` (projects, indexing, code graph, change impact, data management) | both | — | python-api, web, neo4j, qdrant, minio, tusd | embedding provider [assumption] | — |
| `chat` | developer | — | — | chat model | — |
| `frontend` (UI map, API contracts, VS Code alerts) | developer | — | — | — | chat model (AI findings) |
| `schema` (Database schema) | developer | — | — | — | draw.io; chat model (migration review) |
| `data-checks` (data checks and repair) | developer | — | — | — | chat model (drafts) |
| `check-ins` (check-ins, improvement plan, Sentry import) | both | — | — | — | Sentry; chat model (root cause, improvement plan) |
| `handoff` (project handoff) | both | — | — | — | chat model (briefs, notes) |
| `regression` (regression check) | both | — | — | — | chat model (equivalence review) |
| `test-checks` (test bootstrapper, checks for agent-written tests) | developer | `regression` | — | — | — |
| `code-quality` (Assessment) | team | — | — | — | chat model; SonarQube worker; live scanner (live-scanner, live-egress) |
| `release-gate` | team | `regression` | — | — | — |
| `runtime` | developer | — | telemetry-clickhouse (local storage only), telemetry-clickhouse-router, runtime-ssh-tunnel, telemetry-collector-runtime, telemetry-collector-reloader | Docker host | chat model (request analysis) |
| `business-rules` | both | — | — | — | Outline (the installer's existing `outline` choice); chat model (rule checks, test skeletons) |
| `planning` (roadmap, ranking, assignment, next task) | both | — | — | — | chat model (reasons, items from text); Jira and GitLab, set per project |
| `developer-measures` (outside the bundles; off in each project at first) | team | `planning` | — | — | — |
| auth (bundled Keycloak) | — | — | keycloak | no external OIDC issuer | — |

Bundles: `developer` and `team` each hold every module whose audience is theirs or `both`, except those with `bundled: false` (`runtime`, `developer-measures`); `all` = every module. Today that is:

- `developer`: chat, frontend, schema, data-checks, check-ins, handoff, planning, regression, test-checks, business-rules
- `team`: check-ins, handoff, planning, regression, release-gate, code-quality, business-rules

Installer question (fresh interactive installs):

| What will you use this install for? | Selection |
|---|---|
| My own development work | `developer`, then "Add Runtime?" (default no) |
| Release and quality checks | `team` |
| Both, for a shared team | `all` |
| Let me choose | modules picked one by one |

## Normative Behavior

1. WHEN the API starts, the registry MUST read the manifest and `DIA_MODULES` and enable each listed module, each module in a listed bundle, and every module they require.
2. WHEN `DIA_MODULES` is unset or empty, the registry MUST enable every module.
3. WHEN a module is enabled, the API MUST mount its routers; WHEN a module is disabled, the API MUST NOT mount them.
4. WHEN a request reaches an endpoint of a disabled module, the web API MUST answer 404 with code `module_disabled` and the module name.
5. WHEN a CI or IDE token calls a disabled module's endpoint, the web API MUST answer as clause 4, so the release-gate CI step reports `incomplete`.
6. WHEN `GET /api/modules` is called, the API MUST list every manifest module with its status (`enabled`, `disabled`, `degraded`), reason, audience, views and required settings.
7. WHEN the web app loads, it MUST show the views of every enabled module, whatever the signed-in user's role.
8. WHEN a user opens a view of a disabled module by link, the web app MUST show the module's name, why it is off, and who can turn it on.
9. WHEN a user opens Modules, the web app MUST list every module with its audience, purpose, status and reason.
10. WHEN the agent builds its tool list, the catalog MUST offer only tools of enabled modules.
11. WHEN the planner resolves a selection, it MUST start the core's containers and each enabled module's containers, and no others.
12. WHEN a selected module needs a setting that is missing, the planner MUST stop before starting containers and name the module and the setting.
13. WHEN a module's optional setting is missing, the module MUST start and report each dependent feature as unavailable with a reason.
14. WHEN an external OIDC issuer is configured, the planner MUST NOT start the bundled Keycloak.
15. WHEN the installer enables a module, it MUST run that module's setup and verification probes, and only those of enabled modules.
16. WHEN a module is turned off, the install MUST keep the module's data; WHEN it is turned on again, the module MUST read that data.
17. WHEN `release-gate` is enabled, developers MUST see gate outcomes and findings for their own commits, read-only, under My commits and in the IDE.
18. WHEN a user without the operator role views a gate, the web app MUST NOT offer accepting findings or recording baselines.
19. WHEN the import check runs, it MUST fail for:
    - an import from the core into a module;
    - an import from one module into another that the manifest declares neither as `requires` nor, by exact file, as `uses`;
    - an import of a `uses` file outside a function;
    - a `uses` entry that no import needs, or that names no file of that module.
20. WHEN a fresh interactive install starts, the installer MUST ask what the install is for, with the four answers in Surface, and MUST NOT ask for the person's job or role.
21. WHEN the answer is own development work, the installer MUST ask separately whether to add `runtime`, name the containers it adds, and default to no.
22. WHEN a selection is made, the review step MUST list its modules (required ones included), containers, expected memory and missing required settings before anything is changed, and MUST say that `just up-modules` changes the selection later and data is kept.
23. WHEN the user approves the review, the installer MUST save the selection as `modules` in `.install/choices.json` and set `DIA_MODULES` from it; a resumed install MUST use the saved selection without asking again.
24. WHEN an install runs without a terminal, the installer MUST use `modules` from `.install/choices.json`, or `all` when it is absent, and MUST NOT wait for an answer.
25. WHEN an existing install has no saved selection, the installer MUST NOT ask and MUST keep every module on.
26. WHEN a module is enabled, the registry MUST NOT enable another module because of a `uses` entry.
27. WHEN a module would read a `uses` file of a disabled module, it MUST report that part as off, with the module's name, instead of reading it.
28. WHEN the CI step records a deployed commit and `release-gate` is disabled, it MUST print that nothing was recorded and why, and exit 0.
29. WHEN the address names no view, the web app MUST open the first enabled view in navigation order.
30. WHEN an enabled view holds a part of a disabled module, the web app MUST show that part as off, with the module's name.
31. WHEN a module is disabled, the web app MUST hide the buttons and links that lead from other views into it.
32. WHEN a module is disabled, the web server MUST skip its timed work for that module, and accept and ignore Git webhook events that only that module uses.

## Constraints & Invariants

- The manifest is the single list of modules; API, web, installer, planner and agent-tool catalog read it, never their own copies.
- The core imports no module; a module imports the core, `infra/`, the modules it requires, and the exact files it lists under `uses`.
- Module selection changes containers, routes, views and tools, never database schemas or stored data.
- Audience decides which bundle holds a module and is shown on the Modules page. It never hides a view or allows an action; access stays with roles and project membership.
- The installer question decides which modules exist in an install, never who sees them.
- Unset `DIA_MODULES` behaves exactly like the install before this spec.
- A disabled or degraded module is always reported with a reason, never as an empty success.

## Failure Behavior

- F1. IF `DIA_MODULES` names an unknown module or bundle, THEN the API and the planner MUST refuse to start and name it.
- F2. IF the manifest's `requires` form a cycle, THEN the API and the planner MUST refuse to start and name the cycle.
- F3. IF a module's routers fail to import, THEN the API MUST mark the module `degraded` with reason `failed_to_load`, log the error, and start the rest; a core import failure MUST stop startup.
- F4. IF a module's container is unhealthy, THEN `GET /api/modules` MUST report the module `degraded` with the container's name.
- F5. IF the web app's built-in list and `GET /api/modules` disagree, THEN the web app MUST follow `GET /api/modules`.
- F6. IF `modules` in `.install/choices.json` names an unknown module or bundle, THEN the installer MUST stop before changing anything and name it.
- F7. IF `GET /api/modules` cannot be read, THEN the web app MUST show every view and the web server MUST pass requests on to the API.

## Conformance

- Given `DIA_MODULES=release-gate` and an external OIDC issuer, When the stack starts, Then only python-api, web, neo4j, qdrant, minio and tusd run; `regression` is enabled; a chat request answers `module_disabled`; the CI gate step returns an outcome.
- Given `DIA_MODULES=developer`, When a developer signs in, Then the sidebar shows no Assessment or Release gate view, and Modules lists both as disabled with a reason.
- Given a fresh interactive install, When the user answers "My own development work" and accepts the Runtime default, Then the review lists the nine modules of `developer`, no Runtime container starts, and `.install/choices.json` holds the selection.
- Given an existing install with no saved selection, When the installer runs again, Then it asks no module question and every module stays on.
- Given `DIA_MODULES` unset, When the stack starts, Then containers, routes and views match the install before this spec.

Check map (`docker compose run --rm --no-deps python-api python -m pytest tests/<file> -k <name>` unless noted):

- 1–2, 26, F1–F2: test_modules_registry.py::test_resolve_and_refuse
- 3, 10, 16, F3: test_modules_registry.py::test_only_enabled_modules_start
- 4–5, 32, F7: `npx tsx --test tests/modules.test.ts` in @web/ ("disabled module answers module_disabled for browser, IDE and CI")
- 5, 28: `python3 -m unittest ide/ci/release-gate/test_release_gate_step.py` (test_module_that_is_off)
- 6, 13, F4: test_modules_registry.py::test_status_reasons_and_degraded
- 7–9, 17–18, 29–31, F5, F7: `npx tsx --test tests/modulesNav.test.ts` in @web/
- 11–15: `python3 -m unittest scripts/installer/tests/test_modules_plan.py`
- 19: test_module_boundaries.py::test_imports_follow_requires_and_uses, test_core_imports_no_module, test_uses_names_each_link_once_and_inside_a_function; test_modules_registry.py::test_uses_names_files_of_other_optional_modules
- 27: test_modules_registry.py::test_uses_of_a_disabled_module_is_reported_off
- 20–25, F6: `python3 -m unittest scripts/installer/tests/test_modules_choice.py`

## Clarifications

- 2026-12-13: the Platform team found DIA hard to maintain and suggested separate tools; this spec keeps one codebase and makes the deployment modular (see the ADR).
- 2026-12-14: the user split features by audience: Runtime, UI map and Database schema for developers; Assessment, Release gate and Regression for the team.
- 2026-12-25: the user first proposed asking "Developer or DevOps" at install, then agreed to ask what the install is for: the person installing is often not the one using it, and one install can serve both audiences.
- 2026-12-25: `runtime` left the `developer` bundle because it adds four containers; the installer offers it as a separate question.
- 2026-12-25: correction: Outline is optional for `business-rules`, not its own container, so `all` does not start Outline on installs that run without it.
- 2026-12-25: the user confirmed the 13 modules of the manifest. The catalog gained `data-checks`, `check-ins`, `handoff` and `test-checks`; data management and change impact belong to the core.
- 2026-12-25: the core keeps Qdrant, because a revision becomes `ready` only after its vectors are stored (@docs/architecture.md).
- 2026-12-25: the user chose `uses` with exact files for a module that reads another only when it is on. `requires` would form cycles and switch on nearly every module; a list of whole modules would let links grow unnoticed.
- 2026-12-26: the user chose bundles by audience, `runtime` excepted. Turned down: adding only the developer modules, and keeping the bundles at four and three modules.
- 2026-12-26: correction: the catalog named containers that @api/docker-compose.yml does not have (`docker-proxy`, `runtime-agent`); it now names the five of the Runtime profiles.
- 2026-12-26: clause 7 hid views by role before. DIA's roles are viewer, operator and admin, none of which means developer or team, and hiding views would change existing installs. The user chose that a role hides no view.
- 2026-12-26: the user chose that a deploy job which only records the commit passes with a warning while `release-gate` is off, because the deploy already happened (clause 28). Turned down: failing the job. The gate check itself still reports `incomplete` and fails.
