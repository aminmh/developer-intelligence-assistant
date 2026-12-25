---
title: "Assessments Include Live Evidence from a Developer-Run Target"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
  - "security"
---

## Context

The assessment scores one immutable revision from static evidence only. Clause 60 and its constraint keep live latency and throughput out of the Performance score, and clause 44 shows benchmark results apart from it (@.archcore/code-quality/codebase-quality-assessment.spec.md). Some defects only show in a running app: missing security headers and cookie flags, debug tools reachable from outside, routes that answer without a login, error pages that disclose internals, missing attempt limits, and routes that are slow under load. The route authorization check (clauses 63a–63d) and the framework configuration risks (clause 63k) already predict several of these from source, but cannot show that they hold in a running app.

The app already sends HTTP to a developer's running app for benchmarks (@.archcore/code-quality/benchmarks-run-in-background-one-at-a-time.adr.md) and regression replay (@.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md), with origin validation, DNS pinning, auth modes and run limits, and it sends writes only to disposable targets (@.archcore/regression/replay-writes-only-on-disposable-targets.adr.md).

Front-end checks (@api/Python-Service/app/projects/ui_source/frontend_checks.py and the template accessibility collector) read source only. They cannot see the rendered page: computed colour contrast, focus order, how fast the page becomes usable, or errors in the browser console. Lighthouse audits a rendered page for Performance, Accessibility, Best Practices and SEO, from the command line or as a Node module, including pages behind authentication.

On 2026-12-18 the user compared three options: live results kept apart from the score, a separate live score, or live evidence joining the category scores. The user accepted that a score with live evidence depends on the environment as well as the revision, and chose to run the live part inside the assessment and to let live Performance count too.

## Decision

1. **Optional live part in the same run.** When starting an assessment, a user may choose one saved target of the project and a level. The static pipeline runs first; the live part then plans probes from its findings and sends them; scoring runs last over both. One run produces one report. Without a target, the assessment is static only, as today.
2. **HTTP only, developer-run target.** The app never builds, starts or runs project server code, tests or commands. The live part's only actions are HTTP to the chosen target and, for browser audits (point 10), loading its pages in an isolated headless browser, through the benchmark origin validation, DNS pinning, auth modes and credential rules (clauses 37–48).
3. **Three levels, by risk.**
   - Level 0, passive: checks the responses the live part receives (security headers, cookie flags, error disclosure, version banners). It sends no probes of its own beyond the benchmark.
   - Level 1, safe probes (default): GET, HEAD and OPTIONS only. Unauthenticated requests to routes the route authorization check reported unprotected; exposure probes that framework plugins provide for their configuration risks; a fixed list of common leaked paths; a CORS probe with a foreign `Origin`.
   - Level 2, active: only on a target marked disposable. Write-method confirmation of unprotected routes, attempt-limit probes on login routes, ZAP active scan and Schemathesis schema-based fuzzing.
4. **Live evidence joins Security, Reliability and Performance, and Accessibility through browser audits (point 10).** Live findings are normalized like static findings, with route and, where the route maps to a handler, source location. Each static finding a probe can test gets a confirmation state: `confirmed`, `not_reproduced` or `not_tested` with a reason. The rubric weighs a confirmed finding more than the same finding unconfirmed; a `not_reproduced` finding keeps its static weight, because the target's environment may differ from production. [assumption: the weighting follows option 1 discussed on 2026-12-18; confirm the exact rule in the rubric]
5. **Live Performance counts.** When the target has a saved benchmark profile, the live part runs it (routes, workload, auth) and scores each route's p95 latency and error rate against budgets. A static Performance finding reachable from a route over budget is `confirmed`; with tagged spans, a per-request database query count confirms N+1 findings directly. The measurements are also saved as a benchmark record linked to the report. Clauses 44 and 60 and the constraint "Static Performance scores use source evidence" are amended accordingly.
6. **The live part never hides the overall score.** If it fails or is skipped, categories are scored from static evidence and the report states the live outcome and reason. Architecture, Maintainability, Process, Testing, Documentation and Localization never use live evidence.
7. **Provenance and comparability.** A report records the target, origin, level, auth mode, benchmark workload and budgets, live tool versions and the live outcome. Reports that differ in any of these, or where only one has live evidence, compare as non-equivalent (clause 18 amended).
8. **Consent and safety.** A target is usable for the live part only after a project operator or admin records that they own or are authorized to test it. Writes go only to targets marked disposable. The disposable mark (with an optional reset path) becomes a property of the saved target; replay's per-check setting stays until it is migrated. [assumption]
9. **Summaries, not payloads.** The report keeps method, route template, status, timing, matched rule and header or cookie names and flags. A disclosure finding may keep a short excerpt with secret patterns redacted. Request and response bodies, tokens and cookies are never stored.

10. **Browser audits with Lighthouse.** When the revision has front-end routes or the user names pages, the live part runs Lighthouse in headless Chrome on a bounded set of pages, a few runs each, taking the median. Results map to categories: Performance metrics to Performance against budgets; Accessibility audits to Accessibility, confirming static accessibility findings on the components a page renders; HTTPS and CSP audits to Security; console errors and deprecated browser features to Reliability. SEO is not scored. Chrome runs in the scanner container behind the egress proxy, never in the API container. On a target not marked disposable, the browser blocks requests other than GET, HEAD and OPTIONS to the target origin and the report counts them; on a disposable target nothing is blocked. [assumption: the user asked for Lighthouse without choosing between blocking and disposable-only; this combines both] Third-party requests go only to hosts on a per-project list; others are blocked and counted.

Decided by the user on 2026-12-18: points 1, 4, 5, 6, 7 and 10 (Lighthouse in the live part). Points 2, 3, 8 and 9 apply existing decisions to the new part. The exact weighting in point 4 and the limits in @.archcore/code-quality/live-target-evidence.spec.md are assumptions to confirm.

## Alternatives

- **Live results apart from the score, as confirmation badges only.** Recommended first on 2026-12-18 for comparability; the user chose to score live evidence instead.
- **A separate live security score beside the ten categories.** Easiest to compare over time, but the Security score would not reflect what the app does when it runs.
- **A proxy or agent on the app's host, extending the Runtime Docker proxy.** Rejected: it would put a scanner next to the Docker socket the proxy minimizes (@.archcore/runtime-telemetry/docker-proxy-filters-and-trims-docker-api.adr.md), and a proxy in the request path sees payloads Runtime deliberately does not keep. A separate scan runner for targets the app cannot reach stays possible later.
- **Rendered-page checks with axe-core alone.** Lighter than Lighthouse, but gives no page-load Performance or console evidence.
- **Lighthouse only on disposable targets.** Safest against writes sent by page scripts, but most developer targets would get no browser audit.
- **Running the live part as its own run after the assessment.** Rejected by the user: the report would need a second version or the score would arrive late.

## Consequences

- Scores with live evidence describe the revision as run on that target, not the revision alone; the report says so and comparisons mark the difference.
- The rubric version changes, so earlier reports compare as non-equivalent (clause 18).
- Assessment time grows by the live part's budget and the benchmark workload; the 15-minute target in @.archcore/code-quality/close-assessment-gaps-with-panel-review.plan.md applies to the static part only unless the user decides otherwise. [assumption]
- The live part counts as the user's active run under the benchmark run limits; an assessment with a live part cannot start while that user's benchmark or replay runs.
- Framework plugins gain an `exposure_probes` capability that pairs each probe with the configuration risk it confirms; core modules still never name a framework (@.archcore/code-quality/framework-knowledge-lives-in-plugins-over-language-facts.adr.md).
- Level 2 adds ZAP and Schemathesis as pinned tools in an optional scanner container on an internal network whose only exit is an egress proxy allowing the pinned target address, following @.archcore/agent-tools/mcp-servers-reach-only-allowlisted-hosts-through-egress-proxy.adr.md. It is not in the default install, to keep the 8 GB footprint. [assumption: check both licences and record them in @api/THIRD_PARTY_NOTICES.md as @.archcore/code-quality/bundled-security-rules-are-redistributable.adr.md does]
- k6 (pinned in @api/Python-Service/Dockerfile) moves into the scored path; its licence position for a product offered to others should be recorded like the other bundled tools. [assumption]
- Browser audits run the project's client-side JavaScript in DIA's headless Chrome. This is the first time any project code runs on DIA's side; it is bounded to the scanner container, the egress proxy and the browser's sandboxing, and the no-execution rule for builds, tests, commands and server code is unchanged.
- Blocking writes from page scripts can change how a page behaves and what it measures; the report says how many requests were blocked so a score can be read with that in mind.
- Lighthouse results vary between runs and with throttling settings; the report records runs, form factor and throttling, and differences compare as non-equivalent.
- The scanner container grows by Chrome and Node. Lighthouse's licence is recorded in @api/THIRD_PARTY_NOTICES.md with the other bundled tools. [assumption: Apache-2.0, to verify]
- Whether confirmed live findings may block the release gate is a separate decision; @.archcore/release/release-gate-blocks-only-on-confirmed-findings.adr.md is unchanged.
