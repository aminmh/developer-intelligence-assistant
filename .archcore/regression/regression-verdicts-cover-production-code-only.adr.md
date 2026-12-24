---
title: "Regression Verdicts Cover Production Code Only; Code Roles Come from Framework Capabilities"
status: accepted
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Context

The regression check on skiplanner-api (check `rc_e5fc579041cf496ba79c5e97839bbc0e`, Symfony, 2026-12-03) reported 5,475 changed symbols. About 2,500 sat under `tests/Unit`, `tests/Functional` and `tests/Integration`, and about 600 under `migrations/`. All five `suspected_regression` symbols were `DoctrineMigrations\Version2023…::getDescription`. The equivalence reviewer walks symbols in input order with `MAX_REVIEWED = 15` (@api/Python-Service/app/regression/equivalence.py), so its whole budget went to migrations: 15 reviewed, 1,537 skipped with reason `budget`.

Test, migration and generated code changes are real changes, but "does production behavior stay the same" does not apply to them. Counting them buries real risk and burns the review budget. Core regression modules must not branch on language or framework names (@.archcore/regression/regression-evidence-comes-from-framework-capabilities.adr.md), so the core cannot hard-code `tests/` or `migrations/`.

## Decision

- Every changed symbol carries a `role`: `production`, `test`, `migration` or `generated`.
- Roles come from a new framework capability `CODE_ROLES` that yields path-pattern records (`CodeRoleRecord(pattern, role, source)`). Symfony and Laravel providers read their own conventions (for example the `autoload-dev` entries in `composer.json`, `phpunit.xml(.dist)` test suites, Doctrine and Laravel migration paths).
- A path no record matches is `production`. Classifying something as safe by mistake would hide risk, so the default stays conservative.
- Only `production` symbols get verdicts, verdict counts, `uncovered` entries, equivalence review and release-gate findings. Other roles are kept in the stored report with their change kind, counted per role, and shown apart from production code, behind one button per role.
- The stored report stays complete; consumers (web summary, agent tool, release gate) filter by role.

Decided by the user on 2026-12-04 ("Separate group"), in the regression report clean-up plan.

## Alternatives Considered

- **Exclude test and migration code from the report entirely.** Rejected by the user: the developer loses sight of which tests changed, which matters when judging a refactor.
- **Keep today's verdicts and add a UI filter only.** Rejected: the review budget is still spent on migrations, and the release gate still counts their findings.
- **Path heuristics in the core (`tests/`, `migrations/`).** Rejected: breaks the language-neutral core rule.

## Consequences

- Verdict counts and the release gate's regression findings drop sharply for projects with large test suites. That is intended, but checks stored before this change still carry the old counts until re-run.
- A project whose framework plugin has no `CODE_ROLES` provider classifies everything as `production` and gets today's behavior. The report lists the missing capability in `partial`.
- Misclassified production code (for example a custom `tests/` folder that ships) would lose verdicts. The role and the record that assigned it are shown per row, so a developer can spot it.
