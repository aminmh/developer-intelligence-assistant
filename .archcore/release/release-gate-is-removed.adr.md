---
title: "The Release Gate Is Removed; the Regression Check and Verification Stay"
status: accepted
tags:
  - "api"
  - "code-quality"
  - "frontend"
---

## Context

The release gate answered whether a commit may replace what runs in an environment. It came with recorded baselines, acceptances, commit statuses, deployment webhooks, a CI step and an agent tool. On 2026-12-27 the user asked to remove it: "I think it's useless".

Other features read the same regression report: the Regression check and Tests tabs, agent change verification and the improvement plan. Front-end tool reports were uploaded by the gate's CI step.

## Decision

The gate is removed as a whole:

- the module `release-gate`, its tab, its browser and IDE routes, and `get_release_gate` in @ide/mcp/dia_mcp.py;
- baselines, acceptances, commit statuses and the automatic checks on indexing;
- deployment webhook events, which are now accepted and ignored, and the handshake step that checked for commit-status access.

What other features need stays:

- @api/Python-Service/app/regression/findings.py turns a regression report into findings for verification and the improvement plan. Effect names and the stored plan source `gate` keep their names, so stored plans still open.
- Project CI tokens stay, for finding the project and uploading tool reports only. The step is now @ide/ci/tool-reports/upload-reports.sh.
- `DIA_MODULES` that names `release-gate` starts `regression` (`RETIRED` in @api/Python-Service/app/modules/registry.py).
- Rows of `release.sqlite` stay on disk and are still deleted with their project (@api/Python-Service/app/data_admin/paths.py).

## Alternatives

- Switch the module off by default: rejected, because the code, the CI step and the texts would still need upkeep.
- Remove the regression check too: rejected, because verification, the Tests tab and the improvement plan read it.

## Consequences

- Developer Assistant no longer enforces anything in a pipeline. A weakened test is shown for review and nobody records an acceptance.
- Pipelines that run the old CI step fail until the job is deleted, and branch protection that requires `release-gate/<environment>` waits forever until it is changed.
- A regression check starts only when a person or an agent asks for one.
- Drafted Semgrep rules and suggested boundary rules have no one-click save. Boundary rules can still be edited in the regression check, on the Tests tab.
- Front-end release facts (environment variables, removed routes, guards, bundle size, vulnerable packages) have no panel of their own. They still reach verification and the improvement plan.
