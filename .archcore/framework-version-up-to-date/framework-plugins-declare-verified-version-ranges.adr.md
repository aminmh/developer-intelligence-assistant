---
title: "Framework Plugins Declare the Versions They Are Verified Against; List-Like Framework Knowledge Lives in Versioned Data Files"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Context

Framework knowledge lives in plugins (@.archcore/code-quality/framework-knowledge-lives-in-plugins-over-language-facts.adr.md): @api/Python-Service/app/agent/plugins/frameworks/laravel/, `symfony/` and `frontend/` (Vue, React, Angular) turn language facts into normalized records, and framework-neutral checks read those records through `PluginRegistry.collect` (@api/Python-Service/app/agent/core/registry.py). Documentation is already version-exact: the knowledge layer (@.archcore/knowledge-layer/framework-knowledge-layer.spec.md) reads the installed version from `INSTALLED_PACKAGES` and cites the installed copy, the guides branch or the tag.

The plugins themselves are not version-aware in any declared way:

- Each plugin is written against the framework versions its author knew. Some version differences are already handled, but only implicitly. For example, the Laravel plugin reads middleware from `bootstrap/app.php` (Laravel 11 and later) or from `app/Http/Kernel.php` (@api/Python-Service/app/agent/plugins/frameworks/laravel/wiring.py, `authorization.py`). Nothing records which versions were checked.
- When a framework release changes something a plugin relies on, the plugin keeps running and returns incomplete or wrong records. `collect` reports a gap only when a plugin is missing, raises, or returns the wrong record type, so the "partial, never silently clean" rule does not catch a plugin that misreads a newer framework. The result is false error findings (for example "unprotected route") or missed ones.
- Detected versions are rough. Laravel takes the major from the `composer.json` constraint. Symfony stores the raw constraint string and falls back to the `doctrine/orm` constraint, which is not a Symfony version (@api/Python-Service/app/agent/plugins/frameworks/symfony/plugin.py `detect`). Front-end plugins read the `package.json` range. Only PHP has an `INSTALLED_PACKAGES` provider; there is none for npm lockfiles.
- Much framework knowledge is a list held in module constants: guard and route attribute names (`_GUARD_ATTRIBUTES`, `_ROUTE_ATTRIBUTES`), Laravel's default middleware aliases, route and security file locations (`ROUTE_FILES`, `SECURITY_FILES`), config-risk rules, doc-source repositories. A release that only adds or renames an entry still needs a Python change today.

The user wants framework knowledge to stay current as Laravel, Symfony and JavaScript frameworks release, with as little Python change as possible (discussed 2026-12-10 to 2026-12-14).

## Decision

1. **Each framework plugin declares a verified version range per framework package** (for example `laravel/framework >=10.0 <13.0`). The range means "fixtures for these major lines pass", nothing more.
2. **The installed version comes from the lockfile.** It is read from `INSTALLED_PACKAGES` for the framework's own package, falling back to the lowest version the manifest constraint allows, and otherwise unknown. A related package (`doctrine/orm`) never stands in for the framework.
3. **Outside the range, records are kept but marked unverified.** `collect` still returns the plugin's records, marks the capability `partial` with a `version_unverified` (or `version_unknown`) gap naming the installed version and the range, and checks lower error findings built from those records to warnings. The user sees the evidence and is told it may be wrong, instead of seeing confident errors or nothing.
4. **List-like knowledge moves into one data file per plugin** (`knowledge.yml`, schema `plugin-knowledge-1`): supported ranges, attribute and annotation names, middleware aliases, file locations, config-risk rule tables, doc-source repositories. Any entry may carry its own `versions` range. Plugins read lists through one loader. Structural parsing (how routes are registered, how a closure groups middleware) stays in Python. Data where the knowledge is a list, code where it is a shape.
5. **Fixtures prove the ranges.** Each framework has one scenario (routes, guards, config, translations, templates) with expected normalized records, overlaid on the framework's official skeleton at each supported major line and committed without `vendor/` or `node_modules/`. A test fails when a range's upper bound is above the highest line that has a fixture.
6. **A release check runs in the product; building and comparing fixtures stays outside it.** In Settings, an administrator runs the check now ("Update now") or schedules it daily, weekly or monthly (off by default, so the product makes no new outbound calls until someone turns it on). The check looks up the newest stable release of every declared package on Packagist and npm, compares it with the newest verified release and the verified range, and lists upgrade-note sections, read through the knowledge service, that name a value of the plugin's `knowledge.yml`. The product shows the report; it never edits ranges or data and opens no issues. `just framework-watch` on a developer machine or in CI also builds a fixture at each new release and compares its records, because skeleton installers run third-party package scripts that do not belong in the product; it writes a report and opens one GitHub issue per framework and release only when asked. (Revised 2026-12-15 at the user's request; it first said the watch ran only outside the product.)
7. **Languages follow the same rule where a parser is pinned.** The PHP language plugin declares the PHP versions its pinned nikic/php-parser supports; newer PHP makes facts coverage partial.
8. **Order of work:** ranges (1–3) first, then data files (4), then fixtures (5), then the watch (6). Ranges alone close the silent-failure gap; the watch is only useful once fixtures exist.

## Alternatives

- **Release watch only.** Rejected as a first step: without fixtures it can only say "a release exists", and it does nothing for users who upgrade before anyone reacts.
- **Ask the framework at run time** (`artisan route:list --json`, `debug:router --format=json`). Always current, but it executes project code, which this product does not do (@.archcore/regression/regression-check.spec.md, codebase quality assessment).
- **Drop records outside the range.** Rejected: hides useful evidence and makes a minor framework release look like lost coverage. Keeping them as unverified is honest and still useful.
- **One plugin per framework major version.** Rejected: duplicates most code; version branches inside one plugin, plus versioned data entries, cover the real differences.
- **Model-written framework rules from upgrade guides.** Rejected as a source of truth: unverifiable. The watch may cite guides, but a person changes the data.

## Consequences

- A framework release no longer produces confident wrong findings. Until someone verifies it, reports say "Laravel 13.0.2 (lockfile) is newer than the verified range >=10.0 <13.0".
- A release that only adds or renames something becomes a data edit plus a fixture run, with no Python change. Structural changes still need plugin code, kept inside that plugin as before.
- New artifacts to maintain: one `knowledge.yml` per plugin, one scenario per framework, one fixture per supported major line, and a watch script. The product calls Packagist, npm and GitHub only when the release check runs; fixture builds run in CI or on a developer machine, never in the product runtime.
- Each framework's `knowledge.yml` names its newest verified release (`verified`), kept equal to the newest committed fixture by a test, so the product can tell a newer release inside the range from one it has already verified.
- Front-end plugins need the TypeScript/JavaScript language plugin to provide `INSTALLED_PACKAGES` from npm, pnpm and Yarn lockfiles.
- Symfony version detection is corrected (no `doctrine/orm` fallback).
- Proposed by Claude on 2026-12-14 at the user's request; status stays draft until the user accepts it.
