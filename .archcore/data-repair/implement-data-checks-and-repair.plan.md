---
title: "Implement Data Checks and Repair"
status: draft
tags:
  - "api"
  - "diagram-editor"
  - "frontend"
  - "security"
---

## Goal

Let a developer go from "some rows are wrong" to a reviewed, reversible fix without leaving the Database Schema view: pick a table, define the check, count the bad rows, preview the new values, download the fix. Contract: @.archcore/data-repair/data-checks-and-repair.spec.md (`repair#`).

It must work for a project in any language or framework. So the first release (Phases 1 to 3) is built on the database, the source index and plain SQL only, with no ORM or framework code in it. Phase 4 adds data library plugins, which make suggestions exact and package the same SQL as a native migration. Phase 5 adds cause finding and prevention.

Baseline (2026-12-24, `dc5a31b` on `release.1.9.0`):
- **Already there, for any language:**
  - a read-only path into databases in Runtime containers, with scoped tokens and signed results (@api/telemetry-dev/runtime_schema.py, @web/src/server/runtimeSchemaRoutes.ts); containers are found by label, not by language;
  - an engine-aware client and literal encoding (@api/telemetry-dev/runtime_schema_catalog.py);
  - the capability registry with gaps and entry points (@api/Python-Service/app/agent/core/registry.py), and the pattern of plain-text templates filled by a neutral core (`TestTemplateRecord` in @api/Python-Service/app/agent/core/records.py);
  - parsed facts for PHP, Python, JavaScript and TypeScript, installed packages from their lock files, and a Tree-sitter symbol graph for further languages, Go among them;
  - the preview token that ties a download to what was reviewed (@api/Python-Service/app/analysis/schema_draft_routes.py `_preview_token`).
- **Already there, PHP only:** Laravel models with relationships and `$casts`, tables from Laravel migrations, table writers from telemetry.
- **Gaps:**
  - nothing reads an ORM outside PHP;
  - `build_schema_visualization` treats every framework other than Symfony and Doctrine as Laravel (@api/Python-Service/app/agent/schema_visualization/contract.py), so other projects need the live catalog as their schema source;
  - loading that catalog today is for global administrators only, while checks need project operators;
  - `collect` asks framework and language plugins only, so an ORM shared by several frameworks has no home;
  - the client runs fixed catalog queries only and reads no application rows;
  - the MySQL and MariaDB path sets no server-side statement timeout, so stopping the client can leave a query running;
  - `symbol_table` rollups count calls per method and table without the operation, so readers and writers look the same (@api/Python-Service/app/telemetry/rollups.py).

## Tasks

### Phase 1: Safe checks on any supported database

1. [x] T1 Check model and SQL renderer for the seven kinds, with MySQL, MariaDB and PostgreSQL dialects

   - files: @api/Python-Service/app/data_checks/model.py @api/Python-Service/app/data_checks/sql.py @api/Python-Service/app/tests/test_data_check_sql.py
   - covers: repair#16-22, repair#F8
   - notes: `model.py` and `sql.py` use the standard library only; the helper loads the package by path. One dialect class per engine, no engine names elsewhere. Avoid CTEs and window functions in detection queries, because MySQL 5.7 is supported. Test hostile names and constants, two child tables on one parent, null values and text case.
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_data_check_sql.py` passes
   - proof: `pytest tests/test_data_check_sql.py` @ 57ca2b4

2. [x] T2 Store, project routes, Data management registration and the independence test

   - files: @api/Python-Service/app/data_checks/store.py @api/Python-Service/app/data_checks/http.py @api/Python-Service/app/data_admin/paths.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_data_check_store.py @api/Python-Service/app/tests/test_data_check_independence.py @api/Python-Service/app/tests/test_data_admin.py
   - covers: repair#1, repair#7, repair#15, repair#32, repair#F7
   - notes: give every table a `project_id`, so project deletion needs no `CHILD_ROWS` entry. The independence test scans `data_checks/` and the new helper module for names of languages, frameworks, ORMs and migration tools; add it now so later tasks cannot break the rule.
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_data_check_store.py tests/test_data_check_independence.py tests/test_data_admin.py` passes
   - proof: `pytest tests/test_data_check_store.py tests/test_data_check_independence.py tests/test_data_admin.py` @ 7c4a86b

3. [x] T3 Environment setting and execution tokens

   - files: @web/src/server/dataCheckRoutes.ts @web/server.ts @web/tests/dataCheckRoutes.test.ts
   - covers: repair#23-26
   - notes: use `canOperateProject` for operations and the project admin role for the setting. Keep these routes apart from the Runtime schema routes, whose global-administrator rule does not change.
   - done when: web `npx tsx --test tests/dataCheckRoutes.test.ts` passes
   - proof: web `npx tsx --test tests/dataCheckRoutes.test.ts` @ 9a7fa1c

4. [x] T4 Helper operations `describe` and `check`

   - files: @api/telemetry-dev/runtime_data_checks.py @api/telemetry-dev/runtime_setup.py @api/telemetry-dev/runtime_schema.py @api/telemetry-dev/runtime_schema_catalog.py @api/telemetry-dev/test_runtime_data_checks.py
   - covers: repair#3, repair#27-30, repair#F1-F3
   - notes: `describe` reuses the catalog queries and returns a signed schema. Give `Budget` configurable limits and messages; today they say "Catalog". Set `max_execution_time` on MySQL (5.7.8 or later) and `max_statement_time` on MariaDB; keep `statement_timeout` on PostgreSQL. Track used token ids for their lifetime, which `authorize` does not do now.
   - done when: from `api/`, `python3 -m unittest discover -s telemetry-dev -p test_runtime_data_checks.py` passes
   - proof: `python3 -m unittest discover -s telemetry-dev -p test_runtime_data_checks.py` @ ce1ad5b

5. [x] T5 Opt-in live test of all kinds on disposable databases

   - files: @api/telemetry-dev/test_runtime_data_checks_live.py
   - covers: repair#20-22, repair#28-30
   - notes: reuse the fixtures of @api/telemetry-dev/test_runtime_schema_live.py with PostgreSQL 16, MySQL 5.7 and MariaDB 11.4, and add MySQL 8.
   - done when: the suite passes with `RUN_RUNTIME_SCHEMA_LIVE=1`, including a slow query that is gone from the server's process list after the timeout
   - proof: `RUN_RUNTIME_SCHEMA_LIVE=1 python3 -m unittest discover -s telemetry-dev -p test_runtime_data_checks_live.py` @ 124be44

### Phase 2: In the Schema view, for any language

6. [x] T6 Suggestions from the live catalog

   - files: @api/Python-Service/app/data_checks/suggest.py @api/Python-Service/app/tests/test_data_check_suggest.py
   - covers: repair#4, repair#8, repair#14
   - notes: match a column to a table by name in singular and plural and by equal key type; never suggest a relationship the database already enforces. Measure wrong guesses on two real schemas and drop a rule that is wrong more often than right.
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_data_check_suggest.py` passes with no indexed source in the fixture
   - proof: `pytest tests/test_data_check_suggest.py` @ 5f546b6

7. [x] T7 Data checks section: tables from the database, suggestions, manual form, environment choice, results and samples

   - files: @web/src/components/data-checks/DataChecksPanel.vue @web/src/components/data-checks/CheckForm.vue @web/src/components/data-checks/CheckResult.vue @web/src/components/DatabaseSchemaView.vue @web/src/utils/dataChecks.ts @web/tests/dataChecks.test.ts
   - covers: repair#2-4, repair#7, repair#14, repair#31, repair#33, repair#F4-F5
   - notes: a project with no saved analysis must be able to start from "load tables from the database". `DatabaseSchemaView.vue` is already over 600 lines; add one component tag there and nothing else. Test that the request that saves a run holds no sample value.
   - done when: web `npx tsx --test tests/dataChecks.test.ts` and `npm run lint` pass
   - proof: web `npx tsx --test tests/dataChecks.test.ts` and `npm run lint` @ a4aa6a9

8. [x] T8 Draft a check from a description, from source in any indexed language

   - files: @api/Python-Service/app/data_checks/draft.py @api/Python-Service/app/infra/remote_consent.py @web/src/components/data-checks/CheckForm.vue @api/Python-Service/app/tests/test_data_check_draft.py
   - covers: repair#11-14, repair#F6
   - notes: this is how code knowledge reaches projects whose data library has no plugin. Find source by table name, column names and symbols through the existing retrieval and symbol graph. Follow @api/Python-Service/app/telemetry/index_analysis.py for quoted evidence and secret redaction. Tell the developer not to paste row values into the description.
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_data_check_draft.py` passes, and the discount example gives a check that includes the discount on PHP, Python, TypeScript and Go fixtures
   - proof: `pytest tests/test_data_check_draft.py` @ 781229a

### Phase 3: Repair package as SQL

9. [x] T9 Repair rules and the helper's `preview` operation

   - files: @api/Python-Service/app/data_checks/repair.py @api/Python-Service/app/data_checks/sql.py @api/telemetry-dev/runtime_data_checks.py @api/Python-Service/app/tests/test_data_repair.py
   - covers: repair#37-41
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_data_repair.py -k "rules or preview"` passes
   - proof: `pytest tests/test_data_repair.py -k "rules or preview"` @ 50f2330

10. [x] T10 SQL package, with a download tied to the preview

    - files: @api/Python-Service/app/data_checks/package.py @api/Python-Service/app/data_checks/http.py @web/src/server/dataCheckRoutes.ts @api/Python-Service/app/tests/test_data_repair.py
    - covers: repair#42-46, repair#48-56
    - notes: build the package as an ordered list of statements with a role each (create, fill, update, verify, undo, drop); the SQL files and, later, the templates are two ways to write that list. Create the repair table with explicit column types, not `CREATE TABLE … AS SELECT`, which MySQL 5.7 refuses with GTID consistency on.
    - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_data_repair.py -k package` passes
    - proof: `pytest tests/test_data_repair.py -k package` @ 8518b79

11. [x] T11 Opt-in live test that applies and undoes a package

    - files: @api/telemetry-dev/test_runtime_data_checks_live.py
    - covers: repair#44-54
    - notes: cover a null old value, a row changed after the fill, a child row changed after the fill, a count over the limit, more than one batch, a second run, all statements in one transaction, and undo.
    - done when: the suite passes with `RUN_RUNTIME_SCHEMA_LIVE=1` on MySQL 5.7, MySQL 8, MariaDB 11.4 and PostgreSQL 16
    - proof: `RUN_RUNTIME_SCHEMA_LIVE=1 python3 -m unittest discover -s telemetry-dev -p test_runtime_data_checks_live.py` @ 8518b79

12. [ ] T12 Repair dialog: rule, preview, cause status, row limit, warnings and download

    - files: @web/src/components/data-checks/RepairDialog.vue @web/src/components/data-checks/CheckResult.vue @web/tests/dataChecks.test.ts
    - covers: repair#38, repair#41-42, repair#49, repair#55, repair#57
    - done when: web tests pass, and browser checks on two local projects in different languages, one of them not PHP, go from a check to a downloaded package

**Release point.** Update @README.md, then try the flow on one real past incident before starting Phase 4.

### Phase 4: Data library plugins

13. [ ] T13 Plugin kind, capabilities, records and the shared conformance tests

    - files: @api/Python-Service/app/agent/interfaces/data_library.py @api/Python-Service/app/agent/core/registry.py @api/Python-Service/app/agent/core/capability.py @api/Python-Service/app/agent/core/records.py @api/Python-Service/app/agent/interfaces/capabilities.py @api/Python-Service/app/data_checks/suggest.py @api/Python-Service/app/data_checks/package.py @api/Python-Service/app/tests/data_library_conformance.py @api/Python-Service/app/tests/test_data_library_registry.py
    - covers: repair#5-6, repair#9-10, repair#47, repair#F5
    - notes: `collect` includes data library plugins only for the two data capabilities, so existing checks see no new gaps. The conformance tests describe one fixture database once: a relationship without a foreign key, an enum column, a uniqueness rule in code, a soft delete and a renamed table. Every plugin runs them on its own fixture project. Document how to add a library in the module's docstring.
    - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_data_library_registry.py` passes with a sample plugin loaded from an entry point

14. [ ] T14 Prisma: assumptions from the schema file, and a Prisma migration

    - files: @api/Python-Service/app/agent/plugins/data/prisma/plugin.py @api/Python-Service/app/tests/test_data_library_prisma.py
    - covers: repair#6, repair#9-10, repair#47
    - notes: first, because its schema is a data file and its migrations are plain SQL, so it tests the contract with little parsing.
    - done when: the conformance tests pass for Prisma

15. [ ] T15 Django ORM, and SQLAlchemy with Alembic, from Python facts

    - files: @api/Python-Service/app/agent/plugins/data/django_orm/plugin.py @api/Python-Service/app/agent/plugins/data/sqlalchemy/plugin.py @api/Python-Service/app/tests/test_data_library_python.py
    - covers: repair#6, repair#9-10, repair#47
    - notes: cover SQLAlchemy 2 typed mappings and the older `Column` form, and SQLModel only if a project needs it.
    - done when: the conformance tests pass for both, and the SQLAlchemy plugin is detected in a FastAPI and a Flask fixture

16. [ ] T16 Eloquent and Doctrine, from PHP facts

    - files: @api/Python-Service/app/agent/plugins/data/eloquent/plugin.py @api/Python-Service/app/agent/plugins/data/doctrine/plugin.py @api/Python-Service/app/agent/plugins/frameworks/laravel/models.py @api/Python-Service/app/tests/test_data_library_php.py
    - covers: repair#6, repair#9-10, repair#47
    - notes: reuse `parse_models`. It drops the foreign-key argument of relationships and reads the `$casts` property but not the `casts()` method; add both. If the exporter does not provide the method's returned array, raise the facts version. Enum values are already exported. Lint generated PHP as the schema migrations do.
    - done when: the conformance tests pass for both, and T11 passes with the Laravel and Doctrine files

Further libraries (TypeORM, Drizzle, Sequelize, GORM, Hibernate, Entity Framework, Active Record) follow when a project needs one. Each is one plugin that passes the conformance tests. Until then those projects use layers 1 and 2.

### Phase 5: Cause and prevention

17. [ ] T17 Writers of a table, from telemetry where present and from source otherwise

    - files: @api/Python-Service/app/data_checks/cause.py @api/Python-Service/app/telemetry/rollups.py @api/Python-Service/app/telemetry/runtime.py @api/Python-Service/app/tests/test_data_check_cause.py
    - covers: repair#34-36
    - notes: store the operation in `k3`, which is empty for `symbol_table`, and sum over it for existing readers. Hours already rolled up have no operation; show them as "operation unknown". Without telemetry, use the symbol graph and source search, and label the result as possible writers.
    - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_data_check_cause.py` passes, including a project with no telemetry, and the existing Runtime summary tests pass unchanged

18. [ ] T18 Constraint advice and read-only MCP tools

    - files: @api/Python-Service/app/data_checks/prevent.py @web/src/server/ideRoutes.ts @ide/mcp/dia_mcp.py @ide/mcp/test_dia_mcp.py @api/Python-Service/app/tests/test_data_check_prevent.py
    - covers: repair#58-59
    - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_data_check_prevent.py` and the MCP tests pass

## Acceptance Criteria

- Two local projects in different languages, one with no data library plugin, each go from a wrong `orders.total` to a correct count, a preview and a downloaded SQL package, without the developer writing SQL.
- A database with no indexed source reaches the same result with a manual check.
- The core and the helper contain no name of a language, framework, ORM or migration tool, and a test keeps it so.
- The package fixes the rows, a second run changes nothing, and undo restores every row it changed.
- A row edited between the fill and the update is skipped and reported.
- No sample value appears in an API request, a store, a log or a model prompt.
- No route or helper operation accepts SQL.
- A viewer cannot run a check, and no check runs in an environment that was not enabled.
- After Phase 4, a new data library is added without a change under `data_checks/`.
- Python, helper, web and MCP suites pass, with `npm run lint` and `npx vite build`.

## Dependencies

- @.archcore/diagram-editor/runtime-schema-loading.doc.md: the container access, tokens and host association this reuses.
- @.archcore/code-quality/framework-knowledge-lives-in-plugins-over-language-facts.adr.md: the layering this follows. The new plugin kind extends it.
- @.archcore/bug-intelligence/data-investigation-probes.spec.md: shares the idea of predicates from code. T8 and T13 to T16 produce the first ones; tasks T20 and T21 of @.archcore/bug-intelligence/production-bug-intelligence.plan.md should extend them, not build a second set. This plan does not wait for that plan's design-partner gate, because it never touches a customer's production database.
- @.archcore/agent-tools/remote-model-source-access-requires-project-consent.adr.md and @.archcore/security/prompt-guardrails.spec.md: rules for T8.
- @.archcore/code-quality/business-rule-knowledge.spec.md: confirmed rule links that explain a check.
- @.archcore/data-management/data-management.spec.md: project deletion covers the new store.
- Hazard: an admin can enable a production database under a harmless name → the confirmation and the name rule reduce this but cannot detect it; runs stay read-only and time-limited.
- Hazard: a wrong check gives a wrong fix that looks tidy → evidence, plain-words confirmation, the before-and-after preview, the row limit and undo.
- Hazard: without a plugin, suggestions are guesses from names → they are marked as guesses and never run unconfirmed.
- Hazard: the count in staging differs from production → the detection query runs there first, and the row limit is set from that count.
- Hazard: direct updates skip application code → the dialog says so, and the package repeats it.
- Hazard: the database must run in a container that reports to Runtime. A database installed directly on the developer's machine, or a managed one, gets the SQL files only.
- Hazard: the helper gains access to application rows for the first time → T4 and T5 need a security review before release.

## Clarifications

- 2026-12-24: requested by the user, for bugs that leave corrupted data and need detection and fix queries.
- 2026-12-24: decided by the user: DIA runs checks itself on enabled local and staging databases, and gives only files for production; project operators can run checks; the first release generates no row deletion.
- 2026-12-24: decided by the user: the feature is as independent of framework and language as possible, not only for Laravel and Symfony. The plan was reordered for this: the first release has no framework code, AI drafting moved from after the release into it, SQL files became the canonical package, and ORM knowledge moved into data library plugins.
- 2026-12-24: an earlier idea to let a model write `SELECT` statements and filter them was dropped. A test confirmed that `psql` and `mariadb` run shell commands from piped statements, and that `COMMIT` followed by an `UPDATE` leaves the read-only transaction and writes. The bug-intelligence decision also rejects free-form SQL.
- 2026-12-24: the package pattern was tried on MariaDB 10.11 and PostgreSQL 16. With five orders: row limit, value and input guards, a null old value, and undo. With 2,400 bad rows: three update statements split by sequence number, a second run that changed nothing, and the same result inside one transaction. MySQL itself and every migration tool are untested.
- 2026-12-24: agreed by the user after a review of the spec: the earliest and latest time of bad rows are the one row value the API may store; the preview token and the signed preview summary cover the repair rule as well as the check; a download requires that signed summary.
- 2026-12-24: decided by the user: a MySQL or MariaDB check can run on a differently named database. Its `namespace` is null, and suggestions leave it null. The form in T7 does the same, and the SQL files in T10 leave the database name out for such a check.
- 2026-12-24: T7 warns when the latest bad row changed within 24 hours of the run (38 hours when the time has no zone). The other half of repair#33, a bad row newer than the deployed fix, needs the fix revision that repair#42 records, so it belongs to the task that builds repair#42.
- 2026-12-24: T7 added `GET /checks/{id}/query`, which renders the detection query as a file for repair#F4. T10 can build on `render_file` in @api/Python-Service/app/data_checks/sql.py.
- 2026-12-24: T8 finds source by the names of the table and its columns in the text, by symbols, and by the semantic index, and quotes only from the verified archive of the latest indexed Git or uploaded revision. The search is in @api/Python-Service/app/data_checks/evidence.py. An invalid draft goes back to the model once with the reason. The tests use a scripted model.
- 2026-12-24: T8 measured with one external model on four made-up projects, scored by which rows the drafted SQL finds in MySQL. On the questions the prompt was tuned with, 12 of 24 drafts were right before and 21 to 23 of 24 after. On three sets of new questions, 8, 10 and 4 of 12 were right with the final prompt; the first two of those had also guided a change. Wrong drafts mostly used the wrong kind, such as `range` for a comparison of two columns, and then found no rows. Text search only; the symbol graph and semantic index were not part of the measurement.
- 2026-12-24: decided by the user after that measurement: the screen warns when an AI-drafted check finds no bad rows, because a draft that misses the problem looks the same as clean data.
- 2026-12-24: T9 has no screen yet; T12 builds it. The API gives the rules of a check as `repair_rules` in `GET /checks/{id}`, and the web server issues a `preview` token. T10 can build the fill statement on `_Change` in @api/Python-Service/app/data_checks/sql.py, which decides what the preview counts, so the package changes the same rows. On PostgreSQL, a value too large for the column makes the database refuse the whole preview instead of leaving that row.
- 2026-12-24: T10 was built together with the live tests of T11, because the SQL is worth nothing untested. `package_on_many_rows` and `package_of_every_rule` in @api/telemetry-dev/test_runtime_data_checks_live.py cover the notes of T11. The API returns the files as JSON; T12 decides how the browser saves them.
- 2026-12-24: a review of T9 and T10 found ten ways in which a repair could harm data or mislead, all fixed with live tests. T12 has to show the refusals, `triggers`, `on_update` and `time_zone` of a preview, and that a date the developer types is read in that time zone.
- 2026-12-24: T12 was tried in a browser on a trial page with throwaway MySQL and PostgreSQL databases: check, preview, download, files applied, check again, undo. The first real local project was tried the same day: PHP, MariaDB 10.11, 100 tables and about 6 million rows, on a separate trial page, with row values masked. Tables loaded in 5 seconds, 11 checks and 2 previews took about a second each, one package was downloaded, and the server's write counters did not change. A second project that is not PHP is still open. One lesson: a check that finds many rows can also mean that the rule is wrong. So the repair screen now asks whether the rule is right when more than 1,000 rows break it, or more than 1 in 100 and at least 10. [assumption: these numbers] The API also returns the files as one zip. The form does not fill in wrong values from sample rows, because that would send row values to the API that no developer typed.
- 2026-12-24: the second half of repair#33 is still open: DIA does not record when a revision was deployed, only when a container last reported, so a bad row cannot be compared with the time of the fix.
- 2026-12-24: a second independent review, of those fixes and the repair screen, found twelve more problems, all fixed with tests. The serious one: an `ON UPDATE` column that the check reads was overwritten by the update, and the undo could not restore it.
- 2026-12-24: a third review found sixteen problems, the worst one in a fix of the second: a number conversion reported right rows as bad. Decided by the user: simplify, and refuse rare types in repairs instead of supporting each of them.
- 2026-12-24: a fourth review found nothing serious and seven small problems, all fixed. @api/telemetry-dev/test_runtime_data_repair_random_live.py (new, opt-in) applies and undoes random repairs on PostgreSQL, MySQL and MariaDB and compares the whole table after each step. PostgreSQL 12 to 15 are untested.

## Declared Delta

- create spec data-checks-and-repair
- create plan implement-data-checks-and-repair
- none adr framework-knowledge-lives-in-plugins-over-language-facts — extended by a plugin kind in T13, its decision stays
- none spec data-investigation-probes — related, not changed
- none doc runtime-schema-loading — its access rules stay as they are
