---
title: "Implement the Legacy Test Bootstrapper for PHP, Python and JavaScript"
status: draft
tags:
  - "api"
  - "regression"
  - "code-quality"
  - "frontend"
---

## Goal

Help a developer put tests around an app that has none, so they can change it safely, for PHP (Laravel, Symfony), Python (Django, Flask, FastAPI) and JavaScript (Express, NestJS, Next.js, and Angular, React and Vue front ends). The contract is @.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md; it extends the regression check (@.archcore/regression/regression-check.spec.md). The app never runs project code or tests (@.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md).

Baseline (2026-12-19, `release.1.0` at e1eb1ee): the regression check, replay and test bundles existed for Laravel (PHPUnit, Pest; Pest verified on 12.x) and Symfony (WebTestCase, never run). Symfony had no run hints or probe hints. Python and JavaScript back ends had no plugins; front ends had a UI map but no test path. There was no ranking and no way to check generated tests.

Decisions: @.archcore/test-bootstrapper/python-facts-come-from-the-standard-ast-parser.adr.md, @.archcore/test-bootstrapper/javascript-facts-come-from-tree-sitter.adr.md, @.archcore/test-bootstrapper/javascript-tests-call-the-running-app.adr.md, @.archcore/test-bootstrapper/front-ends-get-page-tests-not-http-replay.adr.md, @.archcore/test-bootstrapper/test-priorities-rank-git-churn-complexity-errors-and-reach.adr.md, @.archcore/test-bootstrapper/generated-tests-are-checked-from-reports-the-developer-uploads.adr.md.

## Tasks

### Phase 1: every stack in the regression check

1. [x] T1 Python facts (`ast`), the `python` language plugin, and Django, Flask, FastAPI plugins

   - files: @api/Python-Service/app/agent/core/python_facts.py @api/Python-Service/app/agent/plugins/languages/python/ @api/Python-Service/app/agent/plugins/frameworks/django/ @api/Python-Service/app/agent/plugins/frameworks/flask/ @api/Python-Service/app/agent/plugins/frameworks/fastapi/
   - covers: spec#7-8, spec#11
   - done when: `... pytest tests/test_python_framework_plugins.py` passes
   - proof: `pytest tests/test_python_framework_plugins.py` @ 8b3138a

2. [x] T2 JavaScript facts (Tree-sitter), test listing on the `typescript` language plugin (shared helpers under `languages/javascript/`), and Express, NestJS, Next.js plugins

   - files: @api/Python-Service/app/agent/core/js_facts.py @api/Python-Service/app/agent/plugins/languages/javascript/ @api/Python-Service/app/agent/plugins/frameworks/express/ @api/Python-Service/app/agent/plugins/frameworks/nestjs/ @api/Python-Service/app/agent/plugins/frameworks/nextjs/
   - covers: spec#7-8, spec#11
   - done when: `... pytest tests/test_javascript_framework_plugins.py` passes
   - proof: `pytest tests/test_javascript_framework_plugins.py` @ 8b3138a

3. [x] T3 Front ends: `PAGE_ROUTES` from the UI map and Playwright page tests in the bundle

   - files: @api/Python-Service/app/agent/plugins/frameworks/frontend/plugin.py @api/Python-Service/app/regression/pages.py @api/Python-Service/app/regression/characterize.py @api/Python-Service/app/regression/replay_service.py
   - covers: spec#9-10
   - done when: `... pytest tests/test_javascript_framework_plugins.py -k pages` passes
   - proof: `pytest tests/test_javascript_framework_plugins.py -k pages` @ 68cb00c

4. [x] T4 Symfony run hints and probe hints

   - files: @api/Python-Service/app/agent/plugins/frameworks/symfony/run_hints.py @api/Python-Service/app/agent/plugins/frameworks/symfony/probe_hints.py
   - covers: spec#7
   - done when: `... pytest tests/test_bootstrapper.py -k symfony` passes
   - proof: `pytest tests/test_bootstrapper.py -k symfony` @ 68cb00c

5. [x] T5 Real runs of every new or unverified template; set verified ranges

   - files: @api/Python-Service/scripts/python_templates_live_check.py @api/Python-Service/scripts/javascript_templates_live_check.py @api/Python-Service/scripts/symfony_template_live_check.py
   - covers: spec#8, spec#11
   - done when: each script prints `True` for every framework on each version in the range
   - proof: `python_templates_live_check.py`, `javascript_templates_live_check.py` and `symfony_template_live_check.py` print `True` on every version listed in Clarifications (re-run 2026-12-19) @ b43f55b

6. [x] T6 Routes of non-PHP projects in `backend_routes`, and function handlers in the impact walk

   - files: @api/Python-Service/app/projects/backend_routes.py @api/Python-Service/app/inspection/impact.py
   - done when: `... pytest tests/test_python_framework_plugins.py -k backend_routes` passes
   - proof: `pytest tests/test_python_framework_plugins.py -k backend_routes` @ e70f116

### Phase 2: where to test first

7. [x] T7 Complexity (Tree-sitter, all four languages), Git churn from the stored history, Sentry errors by file, and the ranking

   - files: @api/Python-Service/app/bootstrap/complexity.py @api/Python-Service/app/bootstrap/churn.py @api/Python-Service/app/bootstrap/ranking.py @api/Python-Service/app/bootstrap/service.py
   - covers: spec#1-6, spec F1-F2
   - done when: `... pytest tests/test_bootstrapper.py -k "ranking or handler or missing or git or priorities or complexity"` passes
   - proof: `pytest tests/test_bootstrapper.py -k "ranking or handler or missing or git or priorities or complexity"` @ 8b3138a

8. [x] T8 Route `GET /projects/{id}/test-priorities`, web proxy, and the "Where to test first" panel with an "Ask agent" action per route

   - files: @api/Python-Service/app/bootstrap/http.py @api/Python-Service/app/main.py @web/src/server/regressionRoutes.ts @web/src/components/regression/TestPriorities.vue
   - done when: `cd web && npx tsx --test tests/regressionRoutes.test.ts` passes
   - proof: `npx tsx --test tests/regressionRoutes.test.ts` @ 68cb00c

### Phase 3: check generated tests from uploaded reports

9. [x] T9 Report parsing (JUnit, Cobertura, Clover, lcov, mutation JSON), storage of summaries, verdicts per generated test

   - files: @api/Python-Service/app/bootstrap/reports.py @api/Python-Service/app/bootstrap/verify.py @api/Python-Service/app/regression/store.py
   - covers: spec#12-18, spec F3
   - done when: `... pytest tests/test_bootstrapper.py -k "report or verdicts or uploads"` passes
   - proof: `pytest tests/test_bootstrapper.py -k "report or verdicts or uploads"` @ 8b3138a

10. [x] T10 Report routes, verification route, proxy, and the "Verify the tests" panel

    - files: @api/Python-Service/app/bootstrap/http.py @web/src/components/regression/VerificationPanel.vue
    - done when: `cd web && npx tsx --test --test-name-pattern=reports tests/regressionRoutes.test.ts` passes
    - proof: `npx tsx --test --test-name-pattern=reports tests/regressionRoutes.test.ts` @ 68cb00c

### Phase 4: per change

11. [x] T11 Change coverage from a candidate coverage report, and existing tests to run for the change

    - files: @api/Python-Service/app/bootstrap/verify.py @api/Python-Service/app/bootstrap/service.py
    - covers: spec#19-22, spec F4-F5
    - done when: `... pytest tests/test_bootstrapper.py -k "change_coverage or tests_to_run or uploads"` passes
    - proof: `pytest tests/test_bootstrapper.py -k "change_coverage or tests_to_run or uploads"` @ 8b3138a

### Open

12. [ ] T12 Live check on an indexed revision of each new stack: routes in the regression report link to changed symbols (Python handler names follow `lang_index._module_dotted`; JavaScript handlers are display names and do not link yet) [needs Neo4j and the API container]
13. [ ] T13 `DOC_SOURCES` for Django, Flask, FastAPI, Express, NestJS and Next.js
14. [ ] T14 Django REST framework routers, NestJS `RouterModule`, TypeScript path aliases beyond `@/` and `~/`
15. [ ] T15 Laravel's PHPUnit template has never been run; Symfony is verified on 7.3 only, Laravel Pest on 12.x only: run the live checks on the LTS lines (Symfony 6.4, Laravel 11)
16. [ ] T16 Type-check the two new Vue components in the full web build (the build here ran out of memory after transforming all modules)
17. [ ] T17 Pull reports from CI and start checks from pull requests (needs a GitHub token scope the app does not hold)
18. [ ] T18 Agent tools for priorities and verification next to `regression_check`

## Acceptance Criteria

- A project of any supported stack gets routes or pages, a run checklist, probes and a test bundle with no change to the regression core.
- Generated tests pass on the recorded base version and fail when a recorded response changes, on every version inside each template's verified range.
- "Where to test first" ranks untested, risky routes first and says why; missing factors are named, never counted as zero.
- Uploaded reports turn into per-test verdicts, change coverage and tests to run; nothing is run by the app.

## Dependencies

- @.archcore/regression/regression-check.spec.md, @.archcore/code-quality/framework-knowledge-lives-in-plugins-over-language-facts.adr.md, the Git source sync's stored history, the Sentry issue store.
- Hazard: a project with a tooling `requirements.txt` or `package.json` next to its main manifest → Python markers count only without other manifests; framework run hints need a found app object; NestJS hides Express.
- Hazard: JavaScript handler names do not match graph symbols → routes still rank and test; impact linking is T12.

## Clarifications

- 2026-12-19: the user asked first for Python support, then for the whole feature for PHP, JavaScript and Python with spec, ADRs, plan and patch. Choices: JavaScript covers Express, NestJS, Next.js API routes and front ends; Sentry feeds ranking only; change frequency comes from Git history; all four phases are built.
- 2026-12-19: test runs outside Docker on Python 3.12.3 with the service's light dependencies and the PHP facts exporter installed; heavy packages (llama-index, qdrant, Neo4j drivers) are missing, so many suites do not collect. The whole `tests/` folder: 93 failed, 253 errors on e1eb1ee and the same 93 and 253 with the patch; passes 1354 → 1395 (the 41 new tests). Web: `tests/regressionRoutes.test.ts` 11 passed.
- 2026-12-19: real runs (generated tests pass on a recorded base app and fail after order totals change):
  - Django 4.2.30, 5.2.20, 6.1.4; Flask 2.3.3, 3.1.3; FastAPI 0.100.1, 0.115.14, 0.168.3.
  - express 4.21.2 and 5.3.0; @nestjs/core 10.4.22 and 11.2.14; next 14.2.35 and 15.5.31 (Node 22).
  - symfony/framework-bundle 7.3.11 with PHPUnit 12.5 (first real run of the Symfony template).
  - Playwright page tests on @playwright/test 1.49.1 and 1.66.1 with a Vite React app: recorded on base, a second base run passed, a changed page failed.
- 2026-12-19, found and fixed by those runs:
  - FastAPI 0.100's TestClient has no `follow_redirects` argument; redirects are now turned off per request.
  - Python's `==` treats `True` as `1`; Python templates compare JSON values with their type.
  - Express answers a redirect with a different body for `Accept: application/json` than for replay's Accept header; generated tests (Python, JavaScript, Symfony) now send replay's header.
  - Error pages in development mode put the baseline machine's file paths and stack frames into text assertions; `characterize` now skips machine-specific lines for every stack.
  - node:test's JUnit report names neither file nor class; JavaScript tests now sit in a `describe` block named after the bundle so uploads match.
  - A PHP project with a stray script importing Flask, Django or FastAPI would have got Python run hints; run hints and templates now need a found app object or Django settings.

- 2026-12-19: applied onto `release.1.7.0` as branch `feature/legacy-test-bootstrapper`. That base already had `python` and `typescript` language plugins built on `SourceLanguagePlugin`, so the patch's separate `python` and `javascript` plugins were folded in: the `python` plugin gains `test_conventions` and `installed_packages`, the `typescript` plugin gains `test_conventions` (it already gave installed packages, now the single npm lockfile reader), and both detect from a root manifest (0.9 Python, 0.8 `package.json`) besides file share, so small projects reach the 0.5 threshold of `collect`. Bundle names keep `UpgradeBaseline…` for upgrade baselines. The regression page keeps its tabbed layout: "Where to test first" sits above the compare form, "Verify the tests" below the report tabs.
- 2026-12-19: before merge, three regexes over Python source were replaced with `ast` (@.archcore/code-quality/language-fact-producers.spec.md rule 1): Django's `DJANGO_SETTINGS_MODULE` comes from `os.environ.setdefault(...)` or `os.environ[...] =` in the parsed `manage.py`/`wsgi.py`/`asgi.py`, constants resolved; detection without a manifest checks a file's real absolute imports (`python_facts.top_level_imports`, cached per file), so an import named in a comment, docstring or string no longer counts; `setup.py` requirements come from `setup()`'s `install_requires`, `tests_require` and `extras_require`, following constants and `+`. No bootstrapper module is `retiring` in `tests/test_no_source_regex.py`.

- 2026-12-19, Phase 1 re-proven on the branch: every live check re-run on its listed versions passed (Django 4.2.30, 5.2.20, 6.1.4; Flask 2.3.3, 3.1.3; FastAPI 0.100.1 with `httpx<0.28`, 0.115.14, 0.168.3; express 4.21.2, 5.3.0; @nestjs/core 10.4.22, 11.2.14; next 14.2.35, 15.5.31; @playwright/test 1.49.1, 1.66.1; symfony/framework-bundle 7.3.11). Found and fixed: vite preview listened on `::1` so the page check never saw it and left it running; the Symfony setup lacked `symfony/string` and, without Flex, mixed 8.x components into 7.x; FastAPI 0.100's TestClient breaks on httpx 0.28 (template note added). Symfony 7.3 is blocked by Composer's security advisories now; the check ran in a scratch project with the advisory block turned off. Symfony 7.4.27 also passed (range widening is T15).

## Declared Delta

- create spec legacy-test-bootstrapper
- create adr python-facts-come-from-the-standard-ast-parser, javascript-facts-come-from-tree-sitter, javascript-tests-call-the-running-app, front-ends-get-page-tests-not-http-replay, test-priorities-rank-git-churn-complexity-errors-and-reach, generated-tests-are-checked-from-reports-the-developer-uploads
- change spec regression-check — clarifications only: new providers and a verified Symfony template; no clause changes
