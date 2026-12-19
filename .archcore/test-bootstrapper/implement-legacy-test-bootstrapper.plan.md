---
title: "Implement the Legacy Test Bootstrapper on Top of the Regression Check"
status: draft
tags:
  - "api"
  - "regression"
  - "code-quality"
---

## Goal

Help a developer put a safety net of tests around an app that has none, so they can change it safely. The regression check (@.archcore/regression/regression-check.spec.md) already records a baseline over HTTP, replays it and generates characterization tests. The bootstrapper adds three things around it: more stacks (Python first), a ranked answer to "where do I test first", and a check that generated tests are worth keeping. The app never runs project code or tests (@.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md).

Baseline (2026-12-19, `release.1.0` at e1eb1ee): the regression check, replay and test bundles exist for Laravel (PHPUnit, Pest) and Symfony (WebTestCase). Python projects are indexed into the symbol graph (`projects/lang_index.py`, origin `python-ast`), but no plugin provides routes, run hints, probe hints, test conventions, installed packages or test templates for them. `projects/backend_routes.py` reads Laravel and Symfony only.

Decisions: @.archcore/test-bootstrapper/python-facts-come-from-the-standard-ast-parser.adr.md (Phase 1) and @.archcore/test-bootstrapper/generated-tests-are-checked-from-reports-the-developer-uploads.adr.md (Phase 3).

## Tasks

### Phase 1: Python apps in the regression check

1. [x] T1 Parse Python files with the standard `ast` parser into per-revision facts; load them through `RevisionContext.facts("python")`

   - files: @api/Python-Service/app/agent/core/python_facts.py @api/Python-Service/app/agent/core/revision.py @api/Python-Service/app/tests/test_python_framework_plugins.py
   - covers: none
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_python_framework_plugins.py -k facts` passes
   - proof: `PYTHONPATH=. python -m pytest tests/test_python_framework_plugins.py` (17 passed, Python 3.12.3) on 2026-12-19, outside Docker

2. [x] T2 Add the `python` language plugin with `TEST_CONVENTIONS` (pytest, unittest) and `INSTALLED_PACKAGES` (uv, Poetry, Pipenv lockfiles, exact pins)

   - files: @api/Python-Service/app/agent/plugins/languages/python/ @api/Python-Service/app/agent/plugins/__init__.py
   - covers: none
   - done when: `... pytest tests/test_python_framework_plugins.py -k "tests_are_listed or installed_packages"` passes
   - proof: as T1

3. [x] T3 Add FastAPI, Flask and Django plugins providing `ROUTE_ANALYSIS`, `RUN_HINTS`, `PROBE_HINTS` and `CHARACTERIZATION_TESTS`

   - files: @api/Python-Service/app/agent/plugins/frameworks/fastapi/ @api/Python-Service/app/agent/plugins/frameworks/flask/ @api/Python-Service/app/agent/plugins/frameworks/django/ @api/Python-Service/app/agent/plugins/languages/python/web.py
   - covers: regression-check#9-10, regression-check#19-20, regression-check#25
   - done when: `... pytest tests/test_python_framework_plugins.py -k "routes or hints or templates"` passes
   - proof: as T1

4. [x] T4 Read routes of non-PHP projects in `backend_routes` through the registry, and match free-function handlers in the impact walk

   - files: @api/Python-Service/app/projects/backend_routes.py @api/Python-Service/app/inspection/impact.py
   - covers: regression-check#2
   - done when: `... pytest tests/test_python_framework_plugins.py -k backend_routes` and `tests/test_backend_routes.py` pass
   - proof: as T1; `tests/test_backend_routes.py` has the same single failure with and without the patch (`test_laravel_routes_resolve_aliased_controller_imports`, needs the PHP CLI)

5. [x] T5 Run the generated pytest files for real on recorded sample apps and set each template's verified range

   - files: the three `plugin.py` files (`VERIFIED_RANGE`), @api/Python-Service/scripts/python_templates_live_check.py
   - covers: regression-check#25
   - done when: `python scripts/python_templates_live_check.py --python <env with the framework>` prints `True` for each framework, on each version in the range
   - proof: see Clarifications 2026-12-19 (Django 4.2.30, 5.2.20, 6.1.4; Flask 2.3.3, 3.1.3; FastAPI 0.100.1, 0.115.14, 0.168.3)

6. [ ] T6 Check a real indexed Python revision end to end: routes in the report link to changed symbols, probes come from the routes, and the bundle downloads

   - files: none expected; fixes as found
   - covers: regression-check#2, regression-check#10, regression-check#19
   - done when: a static check between two revisions of a FastAPI or Django sample lists the changed handler's route in `routes`, not in `uncovered`
   - why open: needs Neo4j, an index and the API container. The handler naming (`app\routers\users\get_user`) follows `lang_index._module_dotted`, but whether function symbols in the graph carry exactly that FQN is unconfirmed [assumption]

7. [ ] T7 Provide `DOC_SOURCES` for Django, Flask and FastAPI so probe and symbol-test prompts get the installed version's guides

   - files: `frameworks/<name>/doc_sources.py` for each; @api/Python-Service/app/tests/test_python_framework_plugins.py
   - covers: regression-check#24

8. [ ] T8 Read Django REST framework routers (`router.register(prefix, ViewSet)`) as routes with the viewset's actions

   - files: @api/Python-Service/app/agent/plugins/frameworks/django/routes.py
   - covers: regression-check#10

### Phase 2: Where to test first

9. [ ] T9 Rank files and handlers by risk: how often they changed across the project's stored revisions, complexity (@api/Python-Service/app/code_quality/design_metrics.py), Sentry errors resolved to symbols (@.archcore/runtime-telemetry/sentry-runtime-evidence.spec.md), and routes no test reaches (`testing_checks.reaches`)

   - files: new `api/Python-Service/app/regression/ranking.py`, routes in @api/Python-Service/app/regression/http.py, a section in the Regression tab
   - done when: on a sample with one hot, complex, untested handler, that handler ranks first with each reason cited
   - open question: change frequency from stored revisions only counts revisions the project uploaded. Ask the user whether reading Git history through the Git source sync is wanted.

10. [ ] T10 Start a regression check from the ranking: probes and a baseline checklist for the top routes in one step

### Phase 3: Check generated tests from uploaded reports

11. [ ] T11 Accept JUnit XML uploads for a bundle and mark each test passed on base, failed on base (wrong test) or unverified
12. [ ] T12 Accept coverage XML (Cobertura, coverage.py) and report how much of a change's lines the tests reach
13. [ ] T13 Accept mutation reports (Infection, Stryker, mutmut) and report mutants killed per generated test file
14. [ ] T14 Show verification in the Regression tab and the `regression_check` tool; a test with no result stays `unverified`

### Phase 4: Keep it incremental

15. [ ] T15 Generate characterization tests for the symbols a pull request touches, before the change, from the base revision
16. [ ] T16 Turn a Sentry error into a regression test for its route. Needs its own privacy decision first: @.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md keeps no request payloads.

### Phase 5: JavaScript back ends

17. [ ] T17 Express and NestJS plugins with routes from Tree-sitter facts and Jest or Vitest characterization templates

## Acceptance Criteria

- A Django, Flask or FastAPI project gets routes, a baseline checklist, probes and a pytest bundle with no change to the regression core.
- Generated pytest files pass on the recorded base version and fail when a recorded response changes, on every version inside each template's verified range.
- A project outside a verified range, or with files that do not parse, gets a partial result with the reason.
- `docker compose run python-api python -m pytest` shows no new failures against the known unrelated ones.

## Dependencies

- @.archcore/regression/regression-check.spec.md — the contract Phase 1 extends.
- @.archcore/code-quality/framework-knowledge-lives-in-plugins-over-language-facts.adr.md — facts from the language's own parser.
- Hazard: a project whose import root is not the archive root (`src/` layout, nested packages) → tests import modules without `src.`, and facts match modules by unique suffix → covered for `src/`; other layouts may need the developer to adjust one import line.
- Hazard: an app built inside a factory with configuration from the environment → templates call the factory with no arguments; the setup note asks for the recorded database through the app's own settings.
- Hazard: a PHP or JavaScript project with a tooling `requirements.txt` at its root → `application_root` uses Python markers only when no other manifest exists, and the Python plugin's detection does not stop PHP plugins from providing → test `test_a_php_project_with_a_tooling_requirements_file_is_not_python_and_keeps_its_root`.

## Clarifications

- 2026-12-19: plan created at the user's request ("Add support for Python apps too", then "Write ADR, plan, and patch"). Phase 1 T1-T5 are on branch `feature/python-legacy-testing`, based on `release.1.0` at e1eb1ee.
- 2026-12-19: test runs outside Docker, on Python 3.12.3 with the service's light dependencies (fastapi 0.116.1, tree-sitter-language-pack 1.22.1, pydantic, PyYAML, pytest 8.3.5). Not installed: llama-index, qdrant, Neo4j drivers and other heavy packages, so many suites fail to collect. The whole `tests/` folder gave 97 failed, 253 errors without the patch and the same 97 failed, 253 errors with it; passes went from 1350 to 1367 (the 17 new tests). One existing test listed the builtin plugins exactly and was updated (`test_agent_registry.py::test_builtins_registered`).
- 2026-12-19: real runs of the generated tests. For each framework, a sample app with an orders API (JSON with quotes, backslashes, a dotted key, booleans, null, an empty list, a timestamp and a request id), an HTML page, a redirect and a server error. Each app ran for real on a free port (@api/Python-Service/scripts/python_templates_live_check.py); the baseline was recorded with `regression.replay.execute` (two passes, noise detection; `prepare_target` stubbed to the local port); the bundle came from `build_bundle` with the plugin's template. On the base app all generated tests passed. After the candidate added 1 to order totals, exactly the two total assertions failed.
  - Found and fixed: Starlette before 0.31 has no `follow_redirects` on `TestClient`, so FastAPI 0.100 failed at import. Redirects are now turned off per request.
  - Found and fixed: Python's `==` treats `True` as `1` and `1.0` as `1`, so a JSON type change would pass. Python templates compare with `_same`, which also compares types.
  - Django: CSRF stays enforced and server errors return 500, matching what replay saw over HTTP. A POST without a token recorded 403, and the generated test asserts 403. pytest-django's `django_db_setup` is overridden, so the tests read the recorded database instead of an empty test database, and each test's writes are rolled back.
  - Found in review and fixed: a PHP project with a stray script that imports Flask, Django or FastAPI was detected as that framework by its import alone and would have added `pip install` and port lines to the checklist. Run hints and templates now need a found app object (`Flask()`, `FastAPI()`) or a Django `manage.py` or settings module; test `test_a_stray_framework_import_adds_no_checklist_or_template`.
  - Not covered: apps whose settings need services the test run cannot reach, async views with external I/O, and authentication (replay supports Bearer targets; the generated tests send no token yet).

## Declared Delta

- create adr python-facts-come-from-the-standard-ast-parser
- create adr generated-tests-are-checked-from-reports-the-developer-uploads
- change spec regression-check — clarification only: Python providers added; no clause changes
