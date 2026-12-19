---
title: "Python Apps Join Through a Python Language Plugin; Facts Come from the Standard ast Parser"
status: accepted
tags:
  - "api"
  - "code-quality"
  - "regression"
---

## Context

The regression check and its characterization tests work for Laravel and Symfony only. Its core is language-neutral (@.archcore/regression/regression-evidence-comes-from-framework-capabilities.adr.md), so another stack joins by providing `ROUTE_ANALYSIS`, `RUN_HINTS`, `PROBE_HINTS`, `CHARACTERIZATION_TESTS`, `TEST_CONVENTIONS` and `INSTALLED_PACKAGES` records. The user asked for Python apps (Django, Flask, FastAPI) as the next stack.

The framework-knowledge ADR (@.archcore/code-quality/framework-knowledge-lives-in-plugins-over-language-facts.adr.md) requires language facts to come from the language's own parser, never from regular expressions over source. For PHP that parser is an external CLI whose output is stored per revision. Python's own parser, the standard `ast` module, runs inside the Python service. The app must never import or run project code (@.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md).

## Decision

1. A `python` language plugin (@api/Python-Service/app/agent/plugins/languages/python/) gives `RevisionContext.facts("python")`: every Python file parsed with `ast.parse`, plus imports resolved to dotted names (relative imports included) and module-level constants (@api/Python-Service/app/agent/core/python_facts.py). The plugin provides `TEST_CONVENTIONS` (pytest and unittest) and `INSTALLED_PACKAGES` (`uv.lock`, `poetry.lock`, `Pipfile.lock`, or exact `==` pins in `requirements*.txt`, ecosystem `pypi`).
2. Django, Flask and FastAPI are framework plugins under @api/Python-Service/app/agent/plugins/frameworks/. They read facts and files as data and provide routes, run hints, probe hints and pytest characterization templates. Shared Python web knowledge lives in @api/Python-Service/app/agent/plugins/languages/python/web.py.
3. Facts stay in memory per revision context and are not stored, because parsing is cheap and in-process.
4. A file that does not parse on the service's Python (Python 2 syntax, syntax newer than the image) is listed in `facts.errors` and reported, never guessed.
5. A route handler is named as the symbol graph names Python symbols (`app\routers\users\get_user`, `app\views\ItemView::get`), so the impact walk can link routes to changed symbols. Free functions reach the impact engine as `function:<name>` actions.
6. Projects that are neither Laravel nor Symfony get routes in `projects/backend_routes.py` from any plugin that provides `ROUTE_ANALYSIS`, through the registry, without naming a framework.

## Alternatives

- **Import the app and ask the framework** (Django's URL resolver, `app.routes`, `app.url_map`). Most exact, but it runs project code and needs every dependency installed. Rejected by the no-execution rule.
- **Tree-sitter queries.** Rejected for Python: the standard parser is available in-process, follows the language exactly, and adds no dependency. Tree-sitter stays the route for languages without an in-process parser.
- **The SCIP index or a language server.** They give symbols and references, not decorator arguments or `urlpatterns` contents. They stay the source for the symbol graph.
- **Regular expressions over source.** Rejected by the framework-knowledge ADR.

## Consequences

- The regression check, its baseline checklist, probes and test bundles work for Django, Flask and FastAPI apps with no change to the regression core.
- Routes registered at run time (loops, DRF routers, extensions, mounted sub-apps) are not seen. Django reports them as unread includes. Replay of recorded traffic (HAR import) still covers them.
- Python 2 projects get HTTP replay and the runner-neutral request file, but no static routes or tests.
- The service's Python version (3.12 in the image) decides which syntax parses. A project on a newer Python can lose files to `facts.errors` until the image is upgraded.
- Templates were run for real on the versions in each plugin's `VERIFIED_RANGE`. A project outside the range gets a partial bundle with the reason, as for Laravel.
- `DOC_SOURCES` for the three frameworks is not provided yet. Prompts for probes and symbol tests then go without framework guides, and the capability shows as a gap.
- Proposed on 2026-12-19 for the user's request to support Python apps. Status stays `draft` until the user accepts it.
