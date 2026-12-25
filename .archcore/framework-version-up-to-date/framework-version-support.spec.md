---
title: "Framework Version Support: Verified Ranges, Versioned Knowledge Data, Fixtures and Release Watch"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Purpose & Scope

Normative for how framework and language plugins state which framework versions they are verified against, how a revision's installed version is resolved, what `PluginRegistry.collect` and the checks do when a project is outside a verified range, where list-like framework knowledge is stored, and how fixtures and the release watch prove and maintain the ranges. Decision: @.archcore/framework-version-up-to-date/framework-plugins-declare-verified-version-ranges.adr.md.

Dependents: every framework-neutral check that reads capability records (Code Quality, regression check @.archcore/regression/regression-check.spec.md), the knowledge layer's `DOC_SOURCES` (@.archcore/knowledge-layer/framework-knowledge-layer.spec.md), the Code Quality report's coverage.

Covered: Laravel, Symfony, Vue, React and Angular plugins; the PHP language plugin's parser range; npm, pnpm and Yarn lockfiles read by the TypeScript/JavaScript language plugin.

Not covered: choosing upgrade targets; changing project code; executing project code; the in-process front-end rules in @api/Python-Service/app/projects/ui_source/frontend_checks.py (follow-up); private registries.

## Surface

- Module @api/Python-Service/app/agent/core/versions.py:
  - `VersionRange.parse(text)`: space-separated comparators (`>=10.0 <13.0`), compared numerically on major.minor.patch; a pre-release counts as its release (`13.0.0-beta1` is `13.0.0`). No new runtime dependency.
  - `InstalledVersion(package, version, source)` with `source` in `lockfile | constraint | unknown`.
  - `resolve_installed(packages, locked, constraints, lockfile_problem=None) -> InstalledVersion`: ecosystem-neutral; the caller passes the lockfile versions and manifest constraints it read.
  - `VersionRange.below(version)`: true when the version is newer than the range allows.
  - Each framework plugin provides `installed_version(root) -> InstalledVersion`, built on its language's reader (`languages/php/packages.py` for Composer, `languages/typescript/packages.py` for npm, pnpm and Yarn).
- Module @api/Python-Service/app/agent/core/knowledge_data.py: `load_plugin_knowledge(plugin_dir) -> PluginKnowledge`; `knowledge_for(plugin)`, cached per file version; `PluginKnowledge.supported(package) -> VersionRange | None` (None for `supported: null`, meaning no line is verified yet, or for an unparsable range); `PluginKnowledge.entries(list_name, installed) -> list[dict]` (each `{"value": ..., other keys}`; a list the file does not define raises `KeyError`); `PluginKnowledge.values(list_name, installed)`; `PluginKnowledge.at(installed) -> KnowledgeView`; `lists_for(plugin_class, context) -> KnowledgeView` at the revision's installed version. Each framework plugin's `knowledge.py` exposes `lists(context=None)`, and its providers take an optional `knowledge` view (every entry when omitted).
- File `agent/plugins/frameworks/<name>/knowledge.yml` (and `agent/plugins/languages/<name>/knowledge.yml`, which names `language:` instead of `framework:`), schema `plugin-knowledge-1`. A plugin names its file through a `knowledge_file` class attribute, resolved beside its module; the front-end plugins share one folder and use `vue.knowledge.yml`, `react.knowledge.yml` and `angular.knowledge.yml`. A plugin without `knowledge_file` gets no version checks:

  ```yaml
  schema: plugin-knowledge-1
  framework: symfony
  packages:                       # the framework's own packages, first wins for version resolution
    - name: symfony/framework-bundle
      supported: ">=6.4 <8.0"
    - name: symfony/http-kernel
      supported: ">=6.4 <8.0"
  lists:
    guard_attributes:
      - value: Symfony\Component\Security\Http\Attribute\IsGranted
        label: IsGranted
      - value: Sensio\Bundle\FrameworkExtraBundle\Configuration\IsGranted
        label: IsGranted
        versions: "<7.0"          # an entry applies only inside its range
    security_files:
      - value: config/packages/security.yaml
  ```

- `CapabilityCollection` (@api/Python-Service/app/agent/core/registry.py) gains `unverified: dict[str, dict]` (plugin name to `{installed, source, supported}`); each gap gains `kind` in `not_provided | failed | wrong_type | version_unverified | version_unknown`.
- Coverage JSON gains `framework_versions[]`: `framework`, `package`, `installed`, `source`, `supported`, `verified`, on every capability row, in the `framework-checks` analyzer and in the regression report. A check row whose records include unverified versions gains `unverified_frameworks` and `lowered_to_warning`.
- Lockfiles up to 32 MiB are extracted into the framework evidence tree; other files keep the 2 MiB limit.
- The TypeScript/JavaScript language plugin `agent/plugins/languages/typescript/` providing `INSTALLED_PACKAGES` from `package-lock.json`, `pnpm-lock.yaml` and `yarn.lock`, read as data.
- Fixtures: @api/Python-Service/app/tests/fixtures/frameworks/<framework>/scenario/ (overlay files), `expected/<capability>.json` (normalized records), `<major>/` (skeleton at that line plus overlay, with `fixture.json` naming the exact version and skeleton source).
- Builder `scripts/framework-fixtures.py build <framework> <version>`; watch `scripts/framework-watch.py` (logic in `tests/framework_watch.py`); `just framework-fixtures`, `just framework-fixtures-expected` and `just framework-watch` recipes.
- `knowledge.yml` packages may name `verified`: the newest release a committed fixture proves. A list `upgrade_note_packages` names whose upgrade notes the check reads (default: the framework's own packages).
- In-product release check, @api/Python-Service/app/framework_updates/: `check.run_check()` gives a `framework-check-1` report (one row per declared package with `newest`, `verified`, `supported` and `status` in `verified | newer | outside_range | no_verified_release | not_checked`, plus upgrade-note sections per framework with a newer release); `service` keeps the schedule (`off | daily | weekly | monthly`, settings-store key `frameworkReleaseCheck`) and the latest report (`frameworkReleaseCheckReport`). Routes: `GET /framework-updates`, `PUT /framework-updates/settings`, `POST /framework-updates/check` (internal secret; the last two also `X-Global-Admin`). Web: Settings → Framework support, through `/api/framework-updates*`.

## Normative Behavior

1. WHEN a framework plugin is loaded, the registry MUST read its `knowledge.yml` and one supported range for each package it lists.
2. WHEN the installed version of a detected framework is resolved, the resolver MUST use the revision's `INSTALLED_PACKAGES` record for the first listed package that has one, with source `lockfile`.
3. WHEN no lockfile record names a listed package, the resolver MUST use the lowest version the manifest constraint allows (`^11.2` gives `11.2.0`), with source `constraint`.
4. WHEN neither a lockfile record nor a bounded constraint exists, the resolver MUST return source `unknown` without a version.
5. WHEN resolving a framework's version, the resolver MUST use only the packages the plugin lists for that framework, never a related package such as `doctrine/orm`.
6. WHEN a detected plugin's installed version is inside its supported range, `collect` MUST behave as before this spec.
7. WHEN a detected plugin's installed version is outside its supported range, `collect` MUST keep the plugin's records, list the plugin in `unverified`, and add a `version_unverified` gap naming the installed version, its source and the range.
8. WHEN a detected plugin's installed version is unknown, `collect` MUST keep the plugin's records, list the plugin in `unverified`, and add a `version_unknown` gap.
9. WHEN a collection has a `version_unverified` or `version_unknown` gap, its status MUST be `partial` (or `unavailable` when no plugin provided records).
10. WHEN a check builds a finding from records whose `framework` is listed in `unverified`, it MUST NOT give it error severity; it MUST lower it to warning and append the version reason.
11. WHEN the Code Quality report or the regression report shows coverage, it MUST show each detected framework's installed version, source, supported range and whether it is verified.
12. WHEN a plugin reads a list that its `knowledge.yml` defines (names, aliases, file locations, rule tables, doc sources), it MUST read it through `PluginKnowledge.entries` and MUST NOT hold the same list as a module constant. Patterns that describe syntax (regular expressions, parser logic) stay in code.
13. WHEN a list entry has a `versions` range, `entries` MUST return it only when the installed version is inside that range; entries without one MUST always be returned.
14. WHEN the installed version is unknown, `entries` MUST return entries of every range.
15. WHEN the fixture test runs, it MUST run each capability the plugin advertises on each committed major-line fixture and compare the normalized records with `expected/<capability>.json`, ignoring order.
16. WHEN a plugin's supported range allows a major line that has no committed fixture, the fixture test MUST fail naming the line.
17. WHEN the watch or the in-product check runs, it MUST read every listed package from every framework `knowledge.yml` and look up its newest stable release on Packagist or the npm registry.
18. WHEN the newest release is newer than the newest committed fixture for that package, the watch MUST build a fixture at that release, run the fixture comparison, and report the differences per capability.
19. WHEN the watch or the in-product check reports a newer release, it MUST list the upgrade-note sections between the newest verified release and that release that name a list value from the plugin's `knowledge.yml`, cited through the knowledge service.
19a. WHEN the in-product check finds a release, it MUST report it as `verified`, `newer` (inside the range, after `verified`) or `outside_range`, and a failed lookup as `not_checked`.
19b. WHEN its schedule is `off`, the product MUST NOT run the check except when a global administrator presses "Update now".
20. WHEN the watch finishes, it MUST NOT change any `knowledge.yml`, range or expected file; it MUST write a report and, when asked (`--open-issues`), open one GitHub issue per framework and release. The in-product check MUST NOT change them either and opens no issues.
21. WHEN the PHP language plugin exports facts, it MUST compare the revision's required PHP version (`config.platform.php`, else `require.php`) with the range its pinned parser supports, and mark facts coverage `partial` with the reason when the required version is newer.

## Constraints & Invariants

- No project code is executed by the resolver, the plugins or the fixture test. The fixture builder and the watch install official skeletons only, in CI or on a developer machine, never in the product runtime.
- The product calls Packagist, npm and GitHub only while the release check runs (scheduled, or "Update now"); the schedule is off by default. Fixture builds never run in the product.
- Ranges and list entries change only through a reviewed commit by a person.
- A range's upper bound is exclusive and never above the next major after the highest fixture line.
- Fixtures contain no `vendor/`, `node_modules/`, lockfile secrets or `.env`; each stays under 200 files. [assumption]
- `knowledge.yml` is validated against `plugin-knowledge-1` at load and in the unit suite.
- Since 2026-12-15 the ranges are the lines with passing fixtures: Laravel `>=12.0 <14.0` (12, 13), Symfony `>=6.0 <9.0` (6.4, 7.4, 8.x), Vue `>=3.0 <4.0`, Angular `>=15.0 <16.0`; React has none. Fixture records about files the scenario did not write are compared without their line, since skeletons shift lines between releases.
- Before that, until plan task T14 committed fixtures, ranges covered only the lines the reference projects run: Laravel `>=12.0 <13.0` (pizza-builder), Symfony `>=6.0 <7.0` (skiplanner-api locks 6.3.5), Vue `>=3.0 <4.0` (pizza-builder), Angular `>=15.0 <16.0` (skiplanner-web). React has no verified line (`supported: null`). At T14 the ranges become the major lines that have passing fixtures. [assumption: the targets proposed earlier (Laravel 10–12, Symfony 6.4–7.x, React 18–19, Angular 17–19) are confirmed against current releases at T14]
- The PHP language plugin's `php` range is `>=7.0 <8.6`: the pinned nikic/php-parser v5.8.0 reads up to PHP 8.5.

## Failure Behavior

1. IF a `knowledge.yml` is missing or invalid, THEN the registry MUST keep the plugin registered and report every capability it provides as a `failed` gap with the reason; startup MUST NOT fail.
2. IF a supported range cannot be parsed, THEN `collect` MUST treat the plugin's version as unverified and name the bad range.
3. IF the lockfile is unreadable, THEN the resolver MUST fall back to the constraint and record the lockfile reason in the gap.
4. IF a registry lookup fails or is rate-limited, THEN the watch MUST report the package as not checked, never as unchanged.
5. IF the skeleton cannot be installed or the scenario overlay does not apply at a new release, THEN the watch MUST report that as the result for that release.

## Conformance

An implementation conforms when no detected framework outside its verified range produces an error-severity finding, every coverage view names installed version and range, list-like knowledge comes only from `knowledge.yml`, and every allowed major line has a passing fixture.

Given pizza-builder (Laravel 12, `composer.lock`), When Code Quality runs, Then coverage shows `laravel/framework 12.x (lockfile), supported >=10.0 <13.0, verified` and findings are unchanged.
Given the same revision with `laravel/framework` locked at 13.0.0, When Code Quality runs, Then `route_authorization` is `partial` with a `version_unverified` gap, its route records are still shown, and no route finding has error severity.

Check map (`docker compose run --rm --no-deps python-api python -m pytest tests/<file> -k <name>`), file `test_framework_versions.py` unless noted:

- 1, F1-F2: test_plugin_knowledge.py::test_load_validate_and_failed_gap
- 2-5, F3: test_installed_version_resolution
- 6-9: test_collect_marks_unverified_and_unknown
- 10: test_unverified_findings_lowered_to_warning
- 11: test_coverage_shows_framework_versions
- 12: test_plugin_knowledge.py::test_no_list_constants_in_plugins
- 13-14: test_plugin_knowledge.py::test_entries_by_version
- 15: test_framework_fixtures.py::test_fixture_records_match_expected
- 16: test_framework_fixtures.py::test_every_allowed_line_has_a_fixture
- 17-20, F4-F5: test_framework_watch.py (recorded registry responses, no network)
- 17, 19, 19a-19b, 20 in the product: test_framework_updates.py
- 21: test_php_parser_range

## Clarifications

- 2026-12-15: at the user's request the release check also runs in the product (Settings → Framework support: "Update now" and a daily, weekly or monthly schedule, report only); building fixtures stays in `just framework-watch`. One GitHub issue per framework and release, not per package: Symfony's three packages release together. Upgrade-note values exclude plain lowercase words and where-to-read lists (`upgrade_note_packages`, `doc_sources`); a truncated knowledge excerpt is read in full from its cited document.
- 2026-12-15: Phase 3 built. A fixture is `<framework>/<major>/` with `fixture.json` (schema `framework-fixture-1`: framework, package, exact version, requested line, skeleton source, scenario files, build date, tool versions). The front-end plugins provide no capability records, so rule 15 compares their `analyze()` UI map (routes, components, HTTP calls) as `expected/ui_map.json`. Helpers and the expected-records writer live in `tests/framework_fixtures.py`.
- 2026-12-15: Phase 2 built: list entries are mappings with a required `value`, an optional `versions` range and any other keys. Rule 12 is checked by a test that fails when a module-level constant in a framework plugin repeats a list (all of a list's values, or a single-value list exactly).
- 2026-12-15: Surface updated to what Phase 1 built: resolver signature, `knowledge_file`, `supported: null`, front-end file names, check row fields, lockfile size limit, and initial ranges taken from the reference projects.
- 2026-12-14: written at the user's request after the discussion of 2026-12-10 to 2026-12-14 (ranges first, then fixtures, then the watch; data files where knowledge is a list). Draft until the user accepts it.
- 2026-12-14: the Laravel plugin already handles both `bootstrap/app.php` and `app/Http/Kernel.php`; this spec makes such version knowledge declared and tested, not new.
