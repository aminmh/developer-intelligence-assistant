---
title: "Implement Framework Version Support"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Goal

Build @.archcore/framework-version-up-to-date/framework-version-support.spec.md: framework plugins declare verified version ranges, the installed version comes from lockfiles, projects outside a range get `partial` coverage and no error findings from unverified records, list-like knowledge moves into `knowledge.yml`, fixtures prove each allowed major line, and a release watch reports new releases. Order: ranges, data files, fixtures, watch (@.archcore/framework-version-up-to-date/framework-plugins-declare-verified-version-ranges.adr.md, decision 8).

Baseline (re-checked 2026-12-15 on `release.1.6.0` at e931bac; work on branch `feature/framework-version-ranges`):

- `PluginRegistry.collect` reports gaps only for not provided, failed or wrong type (@api/Python-Service/app/agent/core/registry.py).
- `DetectionResult.version`: Laravel takes the major from the `composer.json` constraint; Symfony keeps the raw constraint and falls back to `doctrine/orm` (@api/Python-Service/app/agent/plugins/frameworks/symfony/plugin.py); front-end plugins take the `package.json` range (@api/Python-Service/app/projects/frontend/ui_map.py `find_apps`).
- `INSTALLED_PACKAGES` exists only for PHP (@api/Python-Service/app/agent/plugins/languages/php/plugin.py). A TypeScript/JavaScript language plugin exists (@api/Python-Service/app/agent/plugins/languages/typescript/plugin.py) but does not provide `INSTALLED_PACKAGES`.
- List constants: Laravel `DEFAULT_ALIASES`, `PROTECTING_CLASSES`, `PUBLIC_CLASSES` (`authorization.py`), `PROVIDER_FILES`, `DEBUG_TOOLS` (`config_risks.py`), `_ROOTS` (`localization.py`), `LARAVEL_DOCS` (`doc_sources.py`); Symfony `_GUARD_ATTRIBUTES`, `SECURITY_FILES` (`authorization.py`), `_ROUTE_ATTRIBUTES`, `ROUTE_FILES` (`routes.py`), config-risk tables (`config_risks.py`), doc sources (`doc_sources.py`).
- Fixtures: @api/Python-Service/app/tests/fixtures/laravel_valid, `laravel_broken`, `plain_php` and others; none per framework version. The PHP CLI pins `nikic/php-parser ^5.7` (@api/Python-Service/php/composer.json).
- No CI workflow in the repository.

## Tasks

### Phase 1: Verified ranges (closes the silent-failure gap)

1. [x] T1 Add `VersionRange`, `InstalledVersion` and `resolve_installed`

   - files: @api/Python-Service/app/agent/core/versions.py @api/Python-Service/app/tests/test_framework_versions.py
   - covers: framework-version-support#2-5, framework-version-support#F3
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_framework_versions.py -k installed_version_resolution` passes
   - proof: `pytest tests/test_framework_versions.py -k installed_version_resolution` @ 2c76977

2. [x] T2 Add the `knowledge.yml` loader with only `packages`, and a file per plugin declaring the framework packages and supported ranges

   - files: @api/Python-Service/app/agent/core/knowledge_data.py @api/Python-Service/app/agent/plugins/frameworks/laravel/knowledge.yml @api/Python-Service/app/agent/plugins/frameworks/symfony/knowledge.yml @api/Python-Service/app/agent/plugins/frameworks/frontend/ (one file per framework) @api/Python-Service/app/tests/test_plugin_knowledge.py
   - covers: framework-version-support#1, framework-version-support#F1-F2
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_plugin_knowledge.py -k load_validate_and_failed_gap` passes
   - note: initial ranges cover only the lines pizza-builder and skiplanner run, until T14 adds fixtures: Laravel `>=12.0 <13.0`, Symfony `>=6.0 <7.0` (skiplanner locks 6.3.5, below the spec's proposed 6.4), Vue `>=3.0 <4.0`, Angular `>=15.0 <16.0` (skiplanner-web); React `supported: null` (no reference project, so no line is verified). Plugins name their file through a `knowledge_file` attribute; the front-end plugins use `<name>.knowledge.yml`
   - proof: `pytest tests/test_plugin_knowledge.py -k load_validate_and_failed_gap` @ 2da0ccb

3. [x] T3 Resolve each plugin's `DetectionResult.version` through `resolve_installed`; drop the `doctrine/orm` fallback

   - files: @api/Python-Service/app/agent/plugins/frameworks/laravel/plugin.py @api/Python-Service/app/agent/plugins/frameworks/symfony/plugin.py @api/Python-Service/app/agent/plugins/frameworks/frontend/plugin.py @api/Python-Service/app/tests/test_agent_detection.py
   - covers: framework-version-support#5
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_agent_detection.py tests/test_framework_versions.py` passes
   - note: plugins resolve through an `installed_version(root)` method; the front-end plugins landed with T4. Detected versions are now full versions (`12.69.1`, or `11.0.0` from `^11.0`) instead of a major or a raw constraint
   - proof: `pytest tests/test_agent_detection.py tests/test_framework_versions.py` @ 6a1188e

4. [x] T4 Make the TypeScript/JavaScript language plugin provide `INSTALLED_PACKAGES` from npm, pnpm and Yarn lockfiles

   - files: @api/Python-Service/app/agent/plugins/languages/typescript/plugin.py @api/Python-Service/app/agent/plugins/languages/typescript/packages.py @api/Python-Service/app/tests/test_framework_versions.py
   - covers: framework-version-support#2
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_framework_versions.py -k lockfile` passes
   - proof: `pytest tests/test_framework_versions.py -k lockfile` @ 6a1188e

5. [x] T5 Mark unverified and unknown versions in `collect`; add `unverified` and gap `kind`

   - files: @api/Python-Service/app/agent/core/registry.py @api/Python-Service/app/tests/test_framework_versions.py @api/Python-Service/app/tests/test_framework_capabilities.py
   - covers: framework-version-support#6-9
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_framework_versions.py -k collect_marks_unverified_and_unknown tests/test_framework_capabilities.py` passes
   - proof: `pytest tests/test_framework_versions.py -k collect_marks_unverified_and_unknown tests/test_framework_capabilities.py` @ 166a4be

6. [x] T6 Lower error findings built from unverified records to warnings, with the version reason

   - files: @api/Python-Service/app/code_quality/framework_evidence.py @api/Python-Service/app/code_quality/route_authorization.py @api/Python-Service/app/code_quality/config_risks.py @api/Python-Service/app/tests/test_framework_versions.py
   - covers: framework-version-support#10
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_framework_versions.py -k unverified_findings_lowered_to_warning` passes
   - note: translation placeholder errors (`localization_checks.py`) are lowered too; findings carry their framework only inside the check runner
   - proof: `pytest tests/test_framework_versions.py -k unverified_findings_lowered_to_warning` @ 2c39b6f

7. [x] T7 Show `framework_versions` in Code Quality and regression coverage

   - files: @api/Python-Service/app/code_quality/service.py @api/Python-Service/app/code_quality/framework_evidence.py @api/Python-Service/app/regression/service.py @web/src/components/CodeQualityView.vue @web/src/components/regression/RegressionCheck.vue @web/src/components/regression/RegressionHeader.vue @api/Python-Service/app/tests/test_framework_versions.py
   - covers: framework-version-support#11
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_framework_versions.py -k coverage_shows_framework_versions` passes and the web build passes
   - note: lockfiles up to 32 MiB now reach the framework evidence tree (other files keep the 2 MiB limit). The views were built, not checked in a running app
   - proof: `pytest tests/test_framework_versions.py -k coverage_shows_framework_versions` and `npm run lint && npm run build` @ 9f71769

8. [x] T8 Declare the PHP versions the pinned parser supports and mark facts coverage partial for newer PHP

   - files: @api/Python-Service/app/agent/plugins/languages/php/knowledge.yml @api/Python-Service/app/agent/plugins/languages/php/packages.py @api/Python-Service/app/index/producer_entries.py @api/Python-Service/app/index/producer_pass.py @api/Python-Service/app/tests/test_framework_versions.py
   - covers: framework-version-support#21
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_framework_versions.py -k php_parser_range` passes
   - note: nikic/php-parser v5.8.0 reads up to PHP 8.5, so the range is `>=7.0 <8.6`; a required version below the range does not make facts partial
   - proof: `pytest tests/test_framework_versions.py -k php_parser_range` @ 9f71769

### Phase 2: List-like knowledge in data files

9. [x] T9 Extend `plugin-knowledge-1` with `lists` and versioned entries; add `PluginKnowledge.entries`

   - files: @api/Python-Service/app/agent/core/knowledge_data.py @api/Python-Service/app/tests/test_plugin_knowledge.py
   - covers: framework-version-support#13-14
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_plugin_knowledge.py -k entries_by_version` passes
   - note: also `PluginKnowledge.values` and `at(installed)`, a `KnowledgeView`, and `lists_for(plugin_class, context)`; each framework plugin has a `knowledge.py` whose `lists(context)` gives its lists at the installed version, and providers take an optional `knowledge` view
   - proof: `pytest tests/test_plugin_knowledge.py -k entries_by_version` @ 9a7d8cd

10. [x] T10 Move Symfony lists into `knowledge.yml`: guard and route attributes, route and security files, config-risk tables, doc sources

    - files: @api/Python-Service/app/agent/plugins/frameworks/symfony/authorization.py @api/Python-Service/app/agent/plugins/frameworks/symfony/routes.py @api/Python-Service/app/agent/plugins/frameworks/symfony/config_risks.py @api/Python-Service/app/agent/plugins/frameworks/symfony/doc_sources.py @api/Python-Service/app/agent/plugins/frameworks/symfony/knowledge.yml
    - covers: framework-version-support#12
    - done when: the Symfony route-authorization result on skiplanner `09c17755` is unchanged (373 route-method pairs, 336 protected, 1 public, 36 unprotected) and `docker compose run --rm --no-deps python-api python -m pytest tests/test_plugin_knowledge.py -k no_list_constants_in_plugins` passes for Symfony
    - note: the local skiplanner-api copy is at `08a64b53`, not `09c17755`; there it gives 375 route-method pairs (339 protected, 1 public, 35 unprotected). Checked instead as a byte-identical snapshot of every capability record and framework finding before and after. Also moved: guard and denial calls, public roles, access-rule and firewall condition keys, profiler bundles, password-hasher sections, weak hashers, test environments, route annotations
    - proof: snapshot of skiplanner-api `08a64b53` and pizza-builder unchanged, and `pytest tests/test_plugin_knowledge.py -k "no_list_constants_in_plugins and symfony"` @ 63a1a17

11. [x] T11 Move Laravel lists into `knowledge.yml`: default middleware aliases, protecting and public classes, provider files, debug tools, translation roots, doc sources

    - files: @api/Python-Service/app/agent/plugins/frameworks/laravel/authorization.py @api/Python-Service/app/agent/plugins/frameworks/laravel/config_risks.py @api/Python-Service/app/agent/plugins/frameworks/laravel/localization.py @api/Python-Service/app/agent/plugins/frameworks/laravel/doc_sources.py @api/Python-Service/app/agent/plugins/frameworks/laravel/knowledge.yml
    - covers: framework-version-support#12
    - done when: pizza-builder `1670d9e` Code Quality findings are unchanged and the T10 test passes for Laravel
    - note: also moved the middleware groups, Kernel class and properties, denial statuses, exceptions and functions, authorize and Gate methods, and controller middleware classes. The guard test found the bootstrap file in `errors.py` and `wiring.py` and the resource route table in `routes_from_facts.py`; they now read `bootstrap_files` and `resource_routes`, which authorizeResource() shares. Not moved: `wiring.py`'s legacy provider files and Kernel property names (its own constants, not caught by the guard)
    - proof: snapshot of pizza-builder (working copy) and skiplanner-api unchanged, and `pytest tests/test_plugin_knowledge.py -k no_list_constants_in_plugins` @ dd0e962

12. [x] T12 Mark version-scoped entries found while moving (for example Sensio `IsGranted`/`Security` only below Symfony 7, Kernel middleware arrays only below Laravel 11)

    - files: the two `knowledge.yml` files @api/Python-Service/app/tests/test_plugin_knowledge.py
    - covers: framework-version-support#13
    - done when: each scoped entry has a test case on both sides of its range [assumption: confirm the Sensio bundle's Symfony constraint before scoping]
    - note: confirmed 2026-12-15 against Packagist and the Symfony repositories: sensio/framework-extra-bundle v6.2.10 (last release) requires `^4.4|^5.0|^6.0`, so its attributes are `<7.0`; `Routing\Annotation\Route` is in 7.4 and gone in 8.0 (`<8.0`); `IS_AUTHENTICATED_ANONYMOUSLY` and the `encoders` section are gone in 6.0 (`<6.0`). `Security\Http\Attribute\Security` never existed and was removed. Laravel entries stay unscoped: an app upgraded to 11 or later may keep `app/Http/Kernel.php`, and `resources/lang` is still read when present
    - proof: `pytest tests/test_plugin_knowledge.py -k entries_by_version` @ 4aaecac

### Phase 3: Fixtures per supported major line

13. [x] T13 Write the fixture builder: official skeleton at an exact version, scenario overlay, strip `vendor/`, `node_modules/` and `.env`, write `fixture.json`

    - files: @scripts/framework-fixtures.py @justfile
    - covers: none (tooling)
    - done when: `just framework-fixtures laravel 12` produces a fixture under 200 files that loads in the API image
    - note: a major line takes its newest stable release (Packagist or npm). Skeletons: `composer create-project` without install (Laravel), Symfony Flex recipes with `vendor/` removed afterwards, create-vue, the Angular CLI, create-vite (React). Lockfiles are real; files the repository ignores are dropped; `--out` builds elsewhere (used by the watch). `just framework-fixtures-expected <framework>` writes `expected/` from the newest line through `tests/framework_fixtures.py`. Needs Composer, PHP, Node and npm on the machine: the Angular 22 CLI needs Node 22.22 or later
    - proof: `just framework-fixtures laravel 12` gives 64 files and `pytest tests/test_framework_fixtures.py -k laravel` passes @ 6602962

14. [x] T14 Write one scenario with expected records per framework, and commit fixtures for every line in the T2 ranges, adjusting ranges to the lines that pass

    - files: @api/Python-Service/app/tests/fixtures/frameworks/laravel/ @api/Python-Service/app/tests/fixtures/frameworks/symfony/ @api/Python-Service/app/tests/fixtures/frameworks/vue/ @api/Python-Service/app/tests/fixtures/frameworks/react/ @api/Python-Service/app/tests/fixtures/frameworks/angular/
    - covers: framework-version-support#15
    - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_framework_fixtures.py -k fixture_records_match_expected` passes
    - note: the scenario includes at least a guarded and an unguarded route, a config risk, a translation key mismatch and a template, so every advertised capability yields records
    - note: committed lines Laravel 12 (12.77.0), Symfony 6 (6.4.51), Vue 3 (3.5.47), Angular 15 (15.2.10); every line in the T2 ranges passes, so no range changed. React has no fixture (its range is `null`). The front-end plugins provide no capability records, so their check is the `analyze()` UI map (routes, components, HTTP calls) in `expected/ui_map.json`
    - note: probes 2026-12-15, not committed: Laravel 13 (13.46.0) gives the expected records. Symfony 7 (7.4.26) and 8 (8.2.1) give no routes: their recipe writes `resource: routing.controllers` in `config/routes.yaml`, which `symfony/routes.py` does not resolve. `code_roles` rows carry a `composer.json` line number that differs between skeletons
    - proof: `pytest tests/test_framework_fixtures.py -k fixture_records_match_expected` @ 6602962

15. [x] T15 Fail the suite when a range allows a major line without a fixture

    - files: @api/Python-Service/app/tests/test_framework_fixtures.py
    - covers: framework-version-support#16
    - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_framework_fixtures.py -k every_allowed_line_has_a_fixture` passes, and fails when a range is widened by hand
    - note: the allowed lines run from the range's lower bound to its exclusive upper bound; a range without both bounds fails. A fixture counts for a line only when its version is inside the range
    - proof: `pytest tests/test_framework_fixtures.py -k every_allowed_line_has_a_fixture` @ 6602962

### Phase 4: Release watch

16. [x] T16 Look up the newest stable release of every listed package on Packagist and npm

    - files: @scripts/framework-watch.py @api/Python-Service/app/tests/test_framework_watch.py
    - covers: framework-version-support#17, framework-version-support#F4
    - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_framework_watch.py -k lookup` passes on recorded responses
    - note: the lookup lives in `framework_updates/check.py`, shared by the watch (`tests/framework_watch.py`, which `scripts/framework-watch.py` runs on the host) and the in-product check. React has no scenario, so it is reported but not built
    - proof: `pytest tests/test_framework_watch.py -k lookup` @ 62cde90

17. [x] T17 Build a fixture at a newer release, run the scenario, report differences per capability

    - files: @scripts/framework-watch.py @api/Python-Service/app/tests/test_framework_watch.py
    - covers: framework-version-support#18, framework-version-support#F5
    - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_framework_watch.py -k diff_and_build_failure` passes
    - note: one build per framework at the newest release its packages name; the comparison runs inside the API image (`docker compose run ... python -m tests.framework_watch analyze`)
    - proof: `pytest tests/test_framework_watch.py -k diff_and_build_failure` @ 62cde90

18. [x] T18 List upgrade-guide sections that mention the plugin's list values, through the knowledge service with `target_version`

    - files: @scripts/framework-watch.py @api/Python-Service/app/knowledge/service.py (reused) @api/Python-Service/app/tests/test_framework_watch.py
    - covers: framework-version-support#19
    - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_framework_watch.py -k upgrade_sections` passes
    - note: checked live 2026-12-15: Symfony 6.4.51 → 7.4.26 gives symfony/routing 7.4 (`Attribute\Route`) and symfony/security-bundle 7.4 (`password_hashers`); Laravel 12 → 13 gives nothing. Plain lowercase words are not searched; truncated excerpts are read in full; `upgrade_note_packages` in Symfony's knowledge.yml adds routing, security-bundle, security-http and translation
    - proof: `pytest tests/test_framework_watch.py -k upgrade_sections` @ 65f1600

19. [x] T19 Write the watch report and open one GitHub issue per package and release; schedule it weekly

    - files: @scripts/framework-watch.py @justfile `.github/workflows/framework-watch.yml` (new; first workflow in the repository) [assumption: GitHub Actions; a scheduled task elsewhere is acceptable]
    - covers: framework-version-support#20
    - done when: a manual run against recorded responses writes the report, opens no issue in dry-run, and leaves every `knowledge.yml` and expected file unchanged
    - note: one issue per framework and release (`--open-issues`; dry run by default). Not scheduled in CI: comparing needs the API image (13.5 GB here). At the user's choice the schedule moved into the product as a report-only check (T20-T22)
    - proof: `just framework-watch --recorded <file> --report-dir <dir>` writes the report, prints "would open (dry run)" and exits 0 with guarded files unchanged @ 62cde90

### Phase 5: Release check in the product (added 2026-12-15 at the user's request)

20. [x] T20 Name the newest verified release in each knowledge.yml and keep it equal to the newest fixture

    - files: @api/Python-Service/app/agent/core/knowledge_data.py the framework `knowledge.yml` files @api/Python-Service/app/tests/test_framework_fixtures.py
    - covers: framework-version-support#19a
    - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_framework_fixtures.py -k verified_names_the_newest_fixture` passes
    - proof: `pytest tests/test_framework_fixtures.py -k verified_names_the_newest_fixture` @ 7468833

21. [x] T21 In-product check, schedule and API

    - files: @api/Python-Service/app/framework_updates/ @api/Python-Service/app/routers/framework_updates.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_framework_updates.py
    - covers: framework-version-support#17, #19, #19a, #19b, #20
    - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_framework_updates.py` passes
    - note: schedule off by default; the lifespan loop polls every 10 minutes and runs the check when due; a failed run is retried after 6 hours; one check at a time
    - proof: `pytest tests/test_framework_updates.py` @ 65f1600

22. [x] T22 Settings → Framework support: Update now, schedule, report

    - files: @web/src/components/config/FrameworkUpdatesCard.vue @web/src/components/RAGConfig.vue @web/server.ts @web/src/index.css
    - covers: framework-version-support#19b
    - done when: the web build passes and the section runs a check and saves a schedule
    - note: checked in a Vite harness with a mocked `/api/framework-updates` (dark, light and phone width), not in the running product with sign-in
    - proof: `npm run lint && npm run build`, harness walkthrough @ 10a3d19

## Acceptance Criteria

- pizza-builder `1670d9e`: coverage shows Laravel's installed version from `composer.lock` as verified; findings are unchanged.
- The same revision with `laravel/framework` locked one major above the range: `route_authorization` is `partial` with a `version_unverified` gap, route records are still listed, and no route finding has error severity.
- skiplanner `09c17755`: Symfony version comes from `symfony/framework-bundle` in `composer.lock`, not from `doctrine/orm`; route-authorization counts are unchanged.
- Widening a range to a line with a passing fixture needs no Python change.
- No plugin holds a list that its `knowledge.yml` defines.
- `docker compose run python-api python -m pytest` shows no new failures against the known unrelated ones.

## Dependencies

- @.archcore/framework-version-up-to-date/framework-version-support.spec.md: the contract this plan builds.
- @.archcore/code-quality/framework-knowledge-lives-in-plugins-over-language-facts.adr.md: plugin layer and `collect`, reused.
- @.archcore/knowledge-layer/framework-knowledge-layer.spec.md: `INSTALLED_PACKAGES`, `DOC_SOURCES` and upgrade notes, reused by T1 and T18.
- Hazard: moving lists changes results without anyone noticing → T10 and T11 are done only when skiplanner and pizza-builder results are unchanged.
- Hazard: front-end detection reads the first `package.json` in a monorepo while the lockfile sits at the root → T4 resolves the lockfile nearest the app root, then the repository root.
- Hazard: official skeletons change within a line (minor releases) → `fixture.json` records the exact version; the watch also runs on new minors within a range.
- Hazard: the watch's issues become noise → one issue per package and release, closed by the commit that widens the range or adds the fixture.
- Hazard: unverified-version warnings make every report look partial right after a release → expected; the report names the range, and the watch shortens the window.

## Clarifications

- 2026-12-15: Phase 4 built, and Phase 5 added at the user's request: the release check also runs in the product (report only, off by default). Full suite: no failures beyond those `release.1.6.0` already has.
- 2026-12-15: after Phase 3, at the user's request, the Symfony routes code resolves `resource: routing.controllers` (Routing's AttributeServicesLoader, first in 7.4) to `src/` through a `route_resource_aliases` entry scoped `>=7.4` (f78db01). Fixtures were committed for Laravel 13 (13.46.0), Symfony 7 (7.4.26) and Symfony 8 (8.2.1), and the verified ranges widened to `laravel/framework >=12.0 <14.0` and Symfony `>=6.0 <9.0` (b13c99e). Fixture records about files the scenario did not write are compared without their line. pizza-builder and skiplanner-api snapshots are unchanged; full suite has no new failures.
- 2026-12-15: Phase 3 built on `feature/framework-version-ranges`. Full suite: no failures beyond those `release.1.6.0` already has. Removing Laravel's `auth` alias from `knowledge.yml` makes the Laravel fixture test fail on `route_authorization`, as it should.
- 2026-12-15: Phase 2 built on `feature/framework-version-ranges`. Full suite: no failures beyond those `release.1.6.0` already has. Every capability record and framework finding on the pizza-builder and skiplanner-api working copies is byte-identical before and after the move.
- 2026-12-15: Phase 1 built on `feature/framework-version-ranges` (from `release.1.6.0`). Full suite: no failures beyond the 24 failures and 5 errors `release.1.6.0` already has (`tests/test_runtime_storage.py` fails to collect on both). Code Quality framework findings on pizza-builder and skiplanner-api working copies are identical to `release.1.6.0`; with `laravel/framework` locked at 13.0.2, pizza-builder keeps all 43 findings, its 6 route errors become warnings and `route_authorization` gains a `version_unverified` gap.
- 2026-12-15: links corrected to the `framework-version-up-to-date` folder; baseline re-checked on `release.1.6.0`; T4 extends the existing TypeScript/JavaScript language plugin instead of adding a new one.
- 2026-12-14: created at the user's request from the discussion of 2026-12-10 to 2026-12-14. The user asked why the release watch was not first; the order is ranges, data, fixtures, watch, because the watch needs fixtures to report anything beyond "a release exists". Draft until the user accepts it.

## Declared Delta

- create adr framework-plugins-declare-verified-version-ranges
- create spec framework-version-support
- create plan implement-framework-version-support
- amend spec codebase-quality-assessment: a clause after 63d for version-unverified coverage and lowered severity (T6, T7)
- none adr framework-knowledge-lives-in-plugins-over-language-facts: extended, not changed
- none spec framework-knowledge-layer: `DOC_SOURCES` moves into data files with the same records (T10, T11)
