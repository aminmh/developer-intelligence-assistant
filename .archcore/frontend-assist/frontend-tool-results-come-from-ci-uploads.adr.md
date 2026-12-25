---
title: "Front-End Tool Results Come from CI Uploads, Not from Running Node Ourselves"
status: accepted
tags:
  - "code-quality"
  - "frontend"
---

## Context

The front-end gaps left after the MCP and consumer-tracing work need results from Node tools: ESLint and `tsc` findings, axe accessibility results, `npm audit` and `npm outdated` for dependency health and upgrades, and bundle stats for size and growth. Each tool needs Node and the project's installed dependencies.

Developer Assistant has neither. The Python service reads source archives, and the analyzer worker (@api/analyzer-worker/worker.py) runs Semgrep and SonarQube on read-only source with no dependency install. Task 32 of the front-end assistance plan dropped ESLint, `tsc`, axe and bundle-size for this reason; in-process pattern rules in @api/Python-Service/app/projects/ui_source/frontend_checks.py stand in for them.

The app already accepts results that a project's own pipeline produced: JUnit XML through `submit_test_results` in @ide/mcp/dia_mcp.py, and release-gate reads and baselines through project CI tokens.

## Decision

Front-end tool results enter Developer Assistant as reports that the project's CI uploads for a commit: ESLint JSON, `tsc` diagnostics, axe JSON, `npm audit --json`, `npm outdated --json`, and bundler stats (webpack `stats.json`, Vite or Rollup manifest).

- An upload is authenticated with the project's CI token and names the commit it was produced for.
- Developer Assistant parses and stores each report beside the revision for that commit, and never installs dependencies or runs Node for a project.
- A revision with no upload reports the tool's area as not measured, never as clean.

Chosen by the user on 2026-12-08, from three options.

## Alternatives Considered

- **The analyzer worker installs dependencies and runs the tools.** It works without CI changes. Rejected: it needs Node, registry network access, and lifecycle-script isolation in the worker, and `npm install` of untrusted manifests is a supply-chain risk the worker does not carry today.
- **Both: CI uploads, with the worker as fallback.** Rejected for now: it carries the full cost of the worker option for projects without CI, and two producers can disagree for one commit.

## Consequences

- Projects need one CI step per tool, or one step that uploads several reports; the release-gate CI action and GitLab template can add it.
- Results match the project's own tool versions and configuration, so findings agree with what developers see locally.
- Projects without CI get no ESLint, axe, dependency or bundle results; the in-process front-end rules stay as the baseline for them.
- The upload route widens what a CI token can write: reports for its own project's commits, nothing else.