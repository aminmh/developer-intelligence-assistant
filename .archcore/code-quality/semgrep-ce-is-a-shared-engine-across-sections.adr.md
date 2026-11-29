---
title: "Semgrep CE Is a Shared Engine Behind an Adapter, Used Across Sections"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Context

Custom Semgrep rules lived only in Code quality → Custom rules. They ran in two places: during an assessment and in a one-off preview. Rule support was narrow: search patterns only, per user, no tests, no autofix and no diff scans. The user (2026-11-29) wants to use as much of Semgrep CE as possible, spread across existing sections, without a section that exists only for rules.

Facts checked against Semgrep 1.181.0 in the API image:
- Without a login, `extra.lines` and `extra.fingerprint` come back as "requires login".
- `dataflow_trace` is never emitted.
- `semgrep --validate` downloads lint rules from the Registry.
- `semgrep --test` needs more than 64 open files.

## Decision

- **One engine.** `@api/Python-Service/app/static_rules/engine.py` defines a `RuleEngine` protocol, implemented by `SemgrepCE`. Every caller uses it: assessments, previews, rule tests, chat tools and regression diff scans. Opengrep (same rule format) could replace it.
- **Offline sandbox, unchanged.** Metrics off, local config only, rlimits, a process-group kill. Validation runs the rules over a one-line file instead of `--validate`.
- **Wider rule format.** `@api/Python-Service/app/code_quality/rules.py` accepts:
  - taint mode (sources, sinks, sanitizers, propagators)
  - extract mode
  - all pattern operators
  - `fix` and `fix-regex`
  - `paths`
  - allowlisted `options`
  - `metadata.framework-versions` version gates

  It refuses join mode, `r2c-internal-*`, supply-chain keys and unknown fields.
- **Rule packs** are scoped to a user or a project, and store annotated test fixtures run with `semgrep --test`.
- **Fingerprints are computed by the app:** rule + normalized matched code, plus a second one over the whole matched lines. A `nosemgrep` comment is detected by the app (the scan uses `--disable-nosem`) and counted as suppressed. A project's `.semgrepignore` is honoured.
- **Sections that use the engine:**
  - **Code quality → Checks:** the editor, tests, SARIF, fix diffs in reports.
  - **Chat:** tools `semgrep_search`, `semgrep_explain_pattern`, `semgrep_test_rule` and `semgrep_fix_preview`, plus the approval-gated `semgrep_save_rule`.
  - **Regression check:** `static_rule_changes` (introduced, fixed, unchanged).

## Alternatives

- **A dedicated Rules section:** rejected by the user.
- **Opengrep now:** same format; kept behind the adapter for later.
- **ast-grep as the engine:** no taint or semantic equivalence. It stays the chat's syntax search.
- **Semgrep Registry rules:** their licence forbids redistribution (@.archcore/code-quality/bundled-security-rules-are-redistributable.adr.md).

## Consequences

- Taint analysis stays within one function (a CE limit). Dataflow traces are unavailable.
- Built-in agent tools are no longer all read-only: `semgrep_save_rule` is side-effecting and waits for approval.
- Regression reports gain a Semgrep diff that needs no git history. Moved code counts as unchanged.
- Version-gated packs run only where the installed version matches. When versions are unknown, gated rules are skipped.