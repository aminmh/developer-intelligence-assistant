---
title: "Checks of a Change Read Every App That Holds Changed Files"
status: accepted
tags:
  - "agent-tools"
  - "regression"
---

## Context

A repository can hold several apps, such as `api/` and `web/`. Language and framework plugins read one app at a time and name its files from its own folder. DIA read one app per repository, chosen by its manifest. A change in another app was not judged: its tests were not found, a weakened test in it was not reported, and its files were `unknown` or `not_verified`. In DIA's own repository the app was `web/`, so no change to the Python API was ever judged.

## Decision

A check that knows which files changed reads each app that holds one of them. The user chose this on 2026-12-31 ("Follow the change").

- An app is an outermost folder with a manifest: `composer.json`, `package.json`, `pyproject.toml` or `go.mod`. A Python marker such as `requirements.txt` counts only outside those folders. Folders of tests, examples and documents do not count. @api/Python-Service/app/agent/core/revision.py (`application_folders`).
- Changed files come from the archives' checksums; before a change they are the files and symbols in the question. At most 8 apps are read, those with most changed files first. @api/Python-Service/app/regression/changed_apps.py.
- Each app is judged by its own tests, routes and reports. A front-end test that fakes `/orders` does not count for the back end's `/orders`.
- Answers name files from the repository's root, without the folder a Git archive adds around it.
- A report whose paths fit two apps counts for neither, and the answer says so. The newest coverage and mutation report of each app count together. @api/Python-Service/app/bootstrap/app_reports.py.
- PHP, TypeScript and Go facts are exported once for the whole archive and filtered per app.
- Used by `test_readiness`, the verification of a check, weakened tests, code roles, module boundaries, package changes, the contract inferred from routes, and replay material.

Assessments, **Where to test first** and other questions without a change still read one app.

## Alternatives

- **One app, and `unknown` for the rest.** This was the behavior before. It is honest but useless for half of a repository with a back end and a front end.
- **Read every app for every question.** Rejected by the user. It costs more time and memory, and an assessment would need scores per app.

## Consequences

- A change in two apps needs evidence for both before the result is `no_difference_found`.
- Tests of an app without changed files are not read. The answer names those apps, since an end-to-end test there may use the changed code.
- A file in no app folder, such as a script, stays `unknown` before a change and `not_verified` after it.
- One test bundle still uses one test runner: that of the app with most changed routes. The notes name the other apps.
- JUnit reports that name tests by class only cannot tell two apps with the same class names apart. Different results then show as mixed, so the result is `not_verified`.
- Measured on DIA's own repository (82 changed files, two apps): about 14 seconds per question, and 1 GB of memory at most.
