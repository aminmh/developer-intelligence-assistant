---
title: "Data Checks and Repair: Find Broken Rows and Generate a Reversible Fix"
status: draft
tags:
  - "api"
  - "diagram-editor"
  - "frontend"
  - "security"
---

## Purpose & Scope

Normative for helping a developer whose data was corrupted by a bug: define what "broken" means, count and sample the broken rows, generate a fix that can be undone, see which code writes the table, and keep the check for later. It starts from a table in the Database Schema view.

The feature works for a project in any language or framework, because its base is the database, not the code. Knowledge about an ORM or a migration tool makes it better but is never required:

| Layer | Needs | Gives |
|---|---|---|
| 1. Database | a reachable MySQL, MariaDB or PostgreSQL database | manual checks, suggestions from the live catalog, runs, preview, SQL repair package |
| 2. Source | indexed source in any language | checks drafted from a description and the code that uses the table |
| 3. Data library plugin | a plugin for the project's ORM or migration tool | exact suggestions with file and line; the package as a native migration |

Not covered:
- running a fix: DIA generates files, the developer runs them;
- any DIA connection to a production database;
- customer-side probes, write provenance and approvals, which stay in @.archcore/bug-intelligence/data-investigation-probes.spec.md;
- deleting rows, merging duplicates, scheduled checks, and a free SQL console;
- databases without SQL, such as MongoDB, and other SQL engines until they have a dialect.

Terms:
- **Check**: a structured statement of what a correct row looks like. It is not SQL. It is the developer-side form of a "predicate" in the data investigation spec.
- **Bad row**: a row of the check's target table that fails the check.
- **Run**: one execution of a check against one database.
- **Repair**: a check plus a rule for the new value, from which DIA generates a repair package.
- **Repair table**: a table the package creates to hold each bad row's key, old value and new value.
- **Dialect**: the part of the renderer and of the helper's client that knows one database engine.
- **Data library**: an ORM or migration tool, for example Eloquent, Doctrine, Django ORM, SQLAlchemy with Alembic, Prisma, TypeORM, GORM or Hibernate. It is separate from the web framework: SQLAlchemy is used with FastAPI and Flask, Prisma with Express, NestJS and Next.js.

Worked example: `orders.total` must equal the sum of `order_items.quantity * order_items.unit_price` minus `orders.discount`. A check without the discount would report every discounted order as broken, so the check links to the code that calculates the total.

## Surface

- Core: @api/Python-Service/app/data_checks/ (new module): check model, SQL renderer with dialects, suggestions, repairs, store and routes. The check model is `data_checks/model.py` and the renderer is `data_checks/sql.py`. Both use the standard library only, because the helper loads the same package by path to validate and render a check itself, as @api/telemetry-dev/live_views_local.py does with `route_match.py`.
- Drafting: @api/Python-Service/app/data_checks/draft.py asks the model and validates its answer, and @api/Python-Service/app/data_checks/evidence.py finds the source to quote. `POST /draft` stores nothing.
- Repair rules: @api/Python-Service/app/data_checks/repair.py, with the standard library only, because the helper loads it too. The rules are `set_null`, `set_value`, `set_column`, `map_values` and `recalculate`. A repair changes one column. A reference over several columns can only be set to null.
- Package: @api/Python-Service/app/data_checks/package.py writes the statements and the files. `POST /checks/{id}/package` returns them for a signed preview and records the download, without the values in the rule. A signed preview is valid for 30 minutes, so that a developer can fill in the form.
- Execution: @api/telemetry-dev/runtime_data_checks.py (new), reusing `Budget`, source verification and host association from @api/telemetry-dev/runtime_schema.py and `Client` from @api/telemetry-dev/runtime_schema_catalog.py. Helper operations: `describe`, `check`, `preview`.
- Routes and execution tokens: @web/src/server/dataCheckRoutes.ts (new), modelled on @web/src/server/runtimeSchemaRoutes.ts.
- UI: a "Data checks" section of its own in @web/src/components/DatabaseSchemaView.vue, so it also works when no schema is loaded there. It follows the table selected on the page. Its components are under @web/src/components/data-checks/, and its calls, form logic and plain words are in @web/src/utils/dataChecks.ts.
- Store: `data_checks.sqlite` with `data_checks`, `data_check_runs`, `data_repairs`, `data_check_environments`.
- Data library plugins: `agent/plugins/data/<name>/` (new) in @api/Python-Service/app/agent/, a third plugin kind next to languages and frameworks in @api/Python-Service/app/agent/core/registry.py, with the entry-point group `ai_agent.data_libraries`. A separate kind keeps an ORM out of framework detection and lets several frameworks share it.
- Capabilities in @api/Python-Service/app/agent/core/capability.py, each optional per plugin:
  - `DATA_ASSUMPTIONS`, giving `DataAssumptionRecord`;
  - `DATA_FIX_TEMPLATES`, giving `DataFixTemplateRecord`.

`DataAssumptionRecord`: `library`, `kind` (a check kind), `table`, `columns`, `target_table`, `target_columns`, `values`, `soft_delete_column`, `symbol`, `file`, `line`.

`DataFixTemplateRecord`: `library`, `tool`, `language`, `file` (path with placeholders), `file_template`, `statement_template`, `undo_template`, `escape` (how SQL text is quoted in the file), `note`. Templates are plain text, like `TestTemplateRecord`, and are never executed by DIA.

Check kinds:

| Kind | A row is bad when | Repair in this version |
|---|---|---|
| `orphan` | a reference points to no parent row | set to null, or to a parent key the developer gives |
| `allowed_values` | the value is outside a fixed set | map each wrong value to a right one |
| `required_when` | a column is null while a condition holds | set from another column or a constant |
| `order` | column A is later or larger than column B | set A or B from another column or a constant |
| `range` | a number is outside a minimum or maximum | set from another column or a constant |
| `aggregate_match` | a stored value differs from a calculation over child rows, beyond a tolerance | recalculate |
| `duplicate` | several rows share a key the code treats as unique | none; detection only |

Check fields: `check_id`, `project_id`, `revision_id` (empty without indexed source), `kind`, `namespace`, `table`, `columns`, `parameters`, `filter`, `origin` (`database`, `data_library`, `drafted_by_ai`, `manual`), `source_references[]`, `rule_document_id`, `status` (`draft`, `confirmed`, `dismissed`).

`namespace` is the schema in PostgreSQL. MySQL and MariaDB have no schemas inside a database, and the database name often differs between environments, so there it can be null: the check then runs on the database the developer picks, and every table it uses is in that database. A check that names a database runs only on that one. PostgreSQL refuses a check without a schema.

Expressions in `parameters` and `filter` allow only: columns of the target or of a declared child table, typed constants, `+ - * /`, comparison, `and`, `or`, `not`, null tests, `coalesce`, `round`, `sum`, `count`, `min`, `max`.

## Normative Behavior

### Independence from language and framework

1. The core and the helper MUST NOT branch on the name of a language, framework, ORM or migration tool. They read only the schema, checks, normalized records and the symbol graph.
2. WHEN a project has no indexed source, or no plugin for its data library, the service MUST still offer manual checks, suggestions from the database, runs, previews and the SQL repair package.
3. WHEN a developer opens Data checks for an enabled environment, the helper's `describe` operation MUST supply tables, columns, keys, foreign keys, unique indexes, enum types and check constraints from the live catalog. It MUST NOT read application rows.
4. WHEN a saved analysis, imported schema or data library record disagrees with the live catalog, the service MUST use the live catalog and show the difference.
5. WHEN the registry collects data library records, it MUST detect the library from the project's packages, imports or schema files, not from its web framework, and MUST report a detected library without a capability as a gap.
6. WHEN a new data library or engine is added, it MUST pass the shared conformance tests without a change to the core.

### Defining a check

7. WHEN a developer opens a table's Data checks, the service MUST list saved checks and suggestions for that table, with the origin of each.
8. WHEN only the database is known, the service MUST suggest, marked as guesses from names or structure: `orphan` for a foreign key the engine has not validated, or for a column named after another table whose key has the same type; `order` for a pair of start and end columns.
9. WHEN a plugin provides `DATA_ASSUMPTIONS`, the service MUST suggest the check each record describes, unless the database already enforces it, and MUST link it to the record's file and line.
10. WHEN a record names a soft-delete column, an `orphan` check MUST count missing parents and soft-deleted parents separately.
11. WHEN a developer describes a symptom in words, the service MUST ask the model for a structured check and MUST reject a draft that names a table, column, function or kind outside the live schema and the check model.
12. WHEN the model drafts a check, the service MUST send only the symptom, the schema of the related tables, source excerpts that use them in whatever language they are written, and linked business rules, under the project's source consent and rule-text setting.
13. WHEN a draft cites source, the service MUST verify that the cited file and lines were in the evidence, and MUST drop a citation that was not.
14. WHEN a check is `drafted_by_ai` or a guess from the database, the UI MUST show it in plain words with its evidence and MUST require the developer to confirm it before it runs.
15. WHEN a check changes, the service MUST return it to `draft` and mark its earlier runs as belonging to an older version.

### Rendering SQL

16. The renderer MUST be the only source of SQL, and it MUST build SQL from a validated check only. No route, helper operation, plugin or model output carries SQL to be executed.
17. Each engine's differences MUST live in its dialect: quoting, constants, null-safe comparison, exact text comparison, time limits, column types, and the update that marks its own rows.
18. The renderer MUST quote every identifier and encode every text constant as hexadecimal, as `literal` and `mysql_literal` do in the catalog module.
19. The renderer MUST refuse an identifier that contains a backslash, a null or a control character.
20. The renderer MUST calculate each child aggregate in its own subquery, never by joining several child tables, so rows are not counted twice.
21. The renderer MUST use null-safe comparison (`<=>` in MySQL and MariaDB, `IS NOT DISTINCT FROM` in PostgreSQL) wherever a value is compared with an expected value.
22. WHEN a check compares text with a fixed set, the renderer MUST compare exact bytes, because the default MySQL collations treat `Paid` and `paid` as equal.

### Running a check

23. WHEN a developer describes a database, runs a check or previews a repair, the web server MUST require the project operator or admin role and the application origin.
24. The web server MUST authorize these operations only for an environment that a project admin has enabled for data checks after confirming it is not production. No environment is enabled by default.
25. The web server MUST refuse to enable an environment named `production`, `prod` or `live`, or a name that starts with one of them followed by a separator. [assumption]
26. WHEN an operation is authorized, the web server MUST issue a token for one use and at most 120 seconds, bound to the user, project, environment, host, container, image, database, operation and, for `check`, the SHA-256 of the check or, for `preview`, the SHA-256 of the check together with its repair rule.
27. WHEN the helper receives a run, it MUST verify the token and the hash it carries, inspect the container before and after, and confirm in the live catalog that every named table is a base table and every named column exists.
28. The helper MUST render the SQL itself and run it in a read-only transaction with a server-side statement timeout, a lock timeout where the engine has one, a total time limit and an output limit. [assumption: 10 s per statement, 30 s in total, 1 MiB]
29. WHEN a run succeeds, the helper MUST return a signed summary (rows checked, bad rows, and the earliest and latest value among bad rows of a creation or update time column, when the check names one and the live catalog gives it a date or time type) and, separately and unsigned, up to 20 sample rows.
30. Sample rows MUST contain only the primary key and the columns the check uses, with every value returned as text, so large numbers keep their precision.
31. WHEN sample rows arrive, the browser MUST keep them in memory only and MUST NOT send them to DIA's API.
32. WHEN the API stores a run, it MUST verify the signature and store the summary, engine, database, environment, time and check version.
33. WHEN the latest bad row changed after the revision that is said to fix the bug was deployed, or within the last 24 hours, the UI MUST warn that the bug may still be active. [assumption: 24 hours]

### Finding the cause and the reach

34. WHEN a check is open, the service MUST list the code that writes the table: from Runtime telemetry where the project has it (insert, update and delete, last seen, calling routes), and otherwise from the symbol graph and source search in any indexed language, labeled as possible writers.
35. The UI MUST state that telemetry is sampled and holds no values, so the list narrows the search and does not prove which request broke a row.
36. WHEN bad rows exist, the service MUST list the tables that refer to the target table and any other saved check that uses the repaired column.

### Proposing a repair

37. WHEN a developer starts a repair, the service MUST offer only the repair rules listed for the check's kind.
38. IF the right value cannot be calculated from the database or given by the developer, THEN the service MUST say so, offer the list of bad keys as a query, and name other places to look (backups, audit tables, logs, external systems). It MUST NOT propose a value.
39. WHEN a repair rule is set, the helper's `preview` operation MUST return, without writing, a signed summary (the number of rows the repair would change, the hash of the check with its repair rule, engine, database and time) and, separately and unsigned, up to 20 rows with key, old value and new value. Clause 31 applies to these rows.
40. The service MUST refuse a repair when the table has no primary key, when the repaired column is part of the primary key or is generated, or when the calculation reads the target table itself as a child. The check remains usable for detection.
41. WHEN the table has triggers or an `ON UPDATE` column, the UI MUST list them, because the update fires them. The UI MUST also say that the update skips application code, such as model hooks, caches and search indexes.
42. Before a download, the developer MUST record whether the cause is fixed: `fixed` with the revision or commit, `not_fixed`, or `unknown`. For the last two, the service MUST add a warning to the package.

### Generating the repair package

43. WHEN a repair is confirmed, the service MUST generate the package from the renderer and fixed templates, without a model.
44. The package MUST contain, in this order: the detection query, the creation of the repair table, the fill, the update, the verification and the undo. Dropping the repair table MUST be a separate file.
45. The package MUST be available as numbered SQL files for every project. This is the complete and canonical form.
46. The package MUST be a list of single statements that need no loop, variable, procedure or application code. Each statement MUST be safe on its own and correct when a tool runs all of them in one transaction, so any migration tool can carry them unchanged.
47. WHEN a detected data library provides `DATA_FIX_TEMPLATES`, the service MUST also offer the same statements in that tool's migration file. A template MUST NOT add, remove or change a statement.
48. The repair table MUST copy the exact column types of the key and the repaired column, and hold `old_value`, `new_value`, `applied_at` and a sequence number given in primary-key order.
49. The developer MUST enter the highest number of rows the package may change, and the update MUST change no row when the repair table holds more than that. The service MUST refuse a limit above 100,000 and suggest a filter that splits the work. [assumption]
50. The update MUST be split by sequence number into statements of at most 1,000 rows each, enough of them to cover the limit. [assumption: 1,000]
51. Each update statement MUST change a row only if its current value still equals `old_value` and the calculation still gives `new_value`, and MUST set `applied_at` in the same statement.
52. The undo MUST restore `old_value` only for rows with `applied_at` whose current value still equals `new_value`, and MUST clear `applied_at` in the same statement.
53. The verification MUST report rows applied, rows skipped because they changed meanwhile, and bad rows left.
54. For MySQL and MariaDB, the package MUST set `READ COMMITTED` for the fill statement only, so the fill does not lock the rows it reads and the tool's connection keeps its own setting.
55. WHEN the target environment is not one DIA can run on, the UI MUST tell the developer to run the detection query there first and enter that count under clause 49.
56. WHEN a package is downloaded, the web server MUST require a valid signed preview summary issued to the same user and project, whose hash equals the hash of the check and repair rule the package is generated from. A changed check or repair rule needs a new preview. The store MUST record who downloaded it and when.

### Preventing a repeat

57. WHEN a developer reports the package as applied, the UI MUST offer to run the check again.
58. WHEN a check finds no bad rows, the service MUST offer the constraint that would enforce it as SQL, and as a framework migration where the schema draft editor supports that constraint.
59. WHEN a coding agent reads checks through MCP, the tools MUST return checks, summaries and source references only, and MUST NOT run a check or create a repair.

## Constraints & Invariants

- DIA never writes to an analyzed database and never runs a repair package.
- Row values never reach DIA's API, store, logs, telemetry or any model. They pass from the helper to the browser of the user who started the run. The one exception is the earliest and latest time in a run's signed summary (clause 29), which the API stores for the warning in clause 33. These two times never reach logs, telemetry, a model or an MCP tool.
- Source quoted to a model leaves out files that hold exported rows: CSV, JSON and similar formats, and SQL or XML files with rows in them. Secrets are removed from a whole file before a part of it is quoted.
- The prompt and the answer of a draft never reach the prompt log, in any mode, because administrators of other projects can read that log.
- The words a developer confirms name the time column, because its earliest and latest value are stored. In an AI draft it can only be a column whose name says creation or change.
- Every PostgreSQL statement names the schema of its operators and functions, so code that another database user planted does not run. A column whose type comes from an extension, such as `citext`, or has a conversion that a user made, is therefore refused in checks and repairs.
- No file holds a transaction statement of its own, because one would end the transaction that a developer has open.
- A repair changes a row only if that makes it right: a bad row stays as it is when the rule has no value for it, when its new value would be bad too, or when the column could not keep the value unchanged. The preview counts all bad rows and the rows to change, so the difference is what the rule leaves.
- The signed preview summary also names the types of the key and of the repaired column, because the package creates its repair table from them.
- A repair is refused where an undo could not work: the database sets or calculates a column of the primary key, a foreign key of another table follows the repaired column on update, other PostgreSQL tables inherit from the table, or its storage engine has no transactions. MySQL 5.7 sets the first `timestamp` column of a table on every update without being asked.
- These refusals look at the previewed database only. The guide tells the developer that the tables must be defined the same way where the files run.
- A repair and its undo change one column only. Columns that MySQL and MariaDB set on every update keep their value, because a check can read them. The screen and the guide name them.
- MySQL and MariaDB show foreign keys of other databases only to an account that may read them all. Without that right, and when an index has the repaired column, the screen and the guide say that such keys are not known.
- Checks, previews and files stop where PostgreSQL's row security hides rows from the account. Where a point in time meets a plain date or a typed value, the preview signs the time zone of its session, and the files stop, or find nothing, in another one. MySQL and MariaDB name the zone of their operating system unreliably, so there it counts only when it is UTC; otherwise such a repair is refused.
- MySQL and MariaDB copy a `timestamp` through the time zone of the session, which loses an hour where the clock is set back. So files that copy one, the undo included, run in UTC, and a repair that needs a zone with a clock change is refused there.
- PostgreSQL checks judge a domain by the type below it. Triggers and foreign keys of partitions count as those of their table, and a single partition has no repair of its own.
- The verification counts the changed rows that an undo cannot restore, for example because a trigger altered the new value.
- Rare types are refused instead of being handled one by one (@api/Python-Service/app/data_checks/fit.py). Repairs support whole and decimal numbers, texts, enums, dates and times of day with a date, booleans, and `uuid`; a binary column can only be set to null. A value is copied only between columns of one kind. Approximate numbers (`real`, `float`, `double`), domains and all other types have no repair.
- A check on approximate numbers is refused where the database would compare them wrongly: a total without a tolerance, a single-precision column against a fraction, or a calculation in a condition. A check that compares a text or enum column with a number or a date is refused too, because MySQL and MariaDB guess what the text means.
- MySQL and MariaDB show triggers only to an account with the `TRIGGER` privilege. Without it, the preview says that the triggers are not known.
- The repair screen never fills in a value from a sample row. A value in a repair rule reaches the API, so the developer has to type it.
- A repair package can contain values the developer typed, such as a mapping. It never contains row values read from a database.
- The helper accepts a check, never SQL. Both `psql` and the `mysql` and `mariadb` clients read statements from standard input, where `\!` and `system` start a shell and `COMMIT` ends the read-only transaction, so filtering SQL text is not a safe substitute.
- A plugin reads project files as data. It never imports, builds or runs project code, and never connects to a database.
- Checks belong to a project. Every read and write goes through the project access check, and the store is part of project deletion (@.archcore/data-management/data-management.spec.md).
- The repair table holds copies of real values. The package names it `dia_repair_<id>` and tells the developer when it can be dropped.

## Failure Behavior

1. IF a statement or the run times out, THEN the helper MUST return `timed_out` with no count, and the UI MUST suggest a narrower filter.
2. IF a table or column of the check is missing in the live database, THEN the helper MUST return `schema_mismatch` naming it, and run nothing.
3. IF the container changed, stopped or no longer reports, THEN the helper MUST discard the result.
4. IF the helper is not running or the environment is not enabled, THEN the UI MUST still offer the detection query as a file, built from a saved or imported schema when there is one.
5. IF no data library is detected, or its plugin lacks a capability, THEN the service MUST name what is missing and what still works, and MUST NOT show an empty list as "no problems".
6. IF source consent is off or the model fails, THEN the service MUST keep manual checks and suggestions usable and say why drafting is not.
7. IF a signature is invalid, expired or belongs to another user, THEN the API MUST reject the run and store nothing.
8. IF the database engine has no dialect, THEN the service MUST say so and list the supported engines.

## Conformance

| Clauses | Check |
|---|---|
| 1 | A test scans the core and the helper for names of languages, frameworks, ORMs and migration tools |
| 2–4 | A database with no indexed source, and one whose project uses a language without a data library plugin, both go from check to SQL package |
| 5–6, 9–10 | One shared fixture database described in several libraries gives the same assumption records apart from `library`, `symbol`, `file` and `line` |
| 11–14 | A draft with an unknown column, a raw SQL string, an unlisted function or an invented citation is rejected or stripped; drafts work on fixtures in at least PHP, Python, TypeScript and Go |
| 16–22 | Renderer tests per kind and dialect; backslash, quote, newline and `;` inside names and constants stay data or are refused; two child tables do not multiply a sum |
| 23–28 | Viewer, foreign origin, environment not enabled, reused or expired token, changed check and changed repair rule are all refused; a slow query is stopped on the server, not only in the client |
| 29–32 | The API request body and the store contain no sample value, and no row value except the two times of clause 29; a non-time column named as the time column is refused; a 17-digit decimal arrives unchanged |
| 38–40 | A table without a primary key and an undecidable value give no package |
| 44–54 | On disposable MySQL, MariaDB and PostgreSQL databases: the package fixes the bad rows, changes nothing over the limit, skips a row whose value or inputs changed after the fill, handles a null old value, changes nothing on a second run, gives the same result inside one transaction, and undo restores every applied row |
| 47 | The statements extracted from each tool's generated file equal the SQL files |
| 56 | A download without a signed preview, with another user's preview, or after the repair rule changed is refused |
| 59 | The MCP tools expose no run or repair operation, and their summaries hold no row time |
