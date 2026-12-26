---
title: "Live Target Evidence in the Assessment"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
  - "security"
---

## Purpose & Scope

Normative for the optional live part of a Code Quality assessment: choosing a developer-run target, the three probe levels, live Performance measurement against budgets, browser audits with Lighthouse, confirmation of static findings, how live evidence reaches the Security, Reliability, Performance and Accessibility scores, and what a report keeps. Decision: @.archcore/code-quality/assessment-includes-live-target-evidence.adr.md. Not covered: starting or deploying the target (the developer's job; the live part only checks that the target is ready and, when the target reports its commit, that it runs the assessed revision, clauses 6a–6f), standalone benchmarks (clauses 29–48 of @.archcore/code-quality/codebase-quality-assessment.spec.md), regression replay, the release gate, and scanning targets the app cannot reach.

## Surface

- Live part, probe planning, passive checks and confirmation: @api/Python-Service/app/code_quality/live.py (session, readiness, revision check, provenance) with stages in @api/Python-Service/app/code_quality/live_checks.py, @api/Python-Service/app/code_quality/live_performance.py, @api/Python-Service/app/code_quality/live_active.py, @api/Python-Service/app/code_quality/live_scanner.py and @api/Python-Service/app/code_quality/live_browser.py, called from the assessment in @api/Python-Service/app/code_quality/service.py.
- Saved targets and origin validation: @api/Python-Service/app/infra/live_targets.py (`validate_origin`, `LiveTargetStore`); target settings, auth modes included: @api/Python-Service/app/infra/target_settings.py (`validate_target`, `TargetStore`).
- k6 runs: @api/Python-Service/app/code_quality/performance.py (`PerformanceStore`).
- Plugin capability for exposure probes: @api/Python-Service/app/agent/core/capability.py (`EXPOSURE_PROBES`), with records from the framework plugins under @api/Python-Service/app/agent/plugins/frameworks/.
- Rubric: @api/Python-Service/app/code_quality/rubrics/.
- Start dialog, target settings and report view: @web/src/components/CodeQualityView.vue, @web/src/components/code-quality/LiveCheckChoice.vue, @web/src/components/code-quality/LiveChecksReport.vue, @web/src/components/code-quality/performance/TargetForm.vue and @web/src/server/codeQualityRoutes.ts.
- Optional scanner container (ZAP, Schemathesis, Lighthouse with headless Chrome) and its egress proxy: @api/scanner/ (images and services) and the `scanner` profile's `live-scanner` and `live-egress` services in @api/docker-compose.yml.
- Pages for browser audits: front-end routes from the UI map index and screen views from browser telemetry (existing Front-End Assistant data).

## Normative Behavior

### Target and start

1. WHEN a user starts an assessment, the API MUST accept an optional saved target of the same project and a level of 0, 1 or 2; without a target the assessment MUST run static only.
2. WHEN a target is given, the API MUST validate its origin with `validate_origin` and pin its address for the whole live part.
3. WHEN a target is given, the API MUST require that a project operator or admin has recorded, for that target, that they own or are authorized to test it, with the user and time.
4. WHEN level 2 is requested, the API MUST require that the target is marked disposable; otherwise it MUST reject the start with the reason.
5. WHEN a target is given and the starting user already has an active benchmark, replay or live part, the API MUST reject the start with 409 and the active run's id.
6. WHEN a user who is not a project operator or admin starts an assessment with a target, the API MUST reject the start, as benchmark runs do.

### Target readiness and revision (added 2026-12-19)

6a. WHEN a user saves a target, the API MUST accept an optional health path and an optional revision check, which is either a path answering JSON with the running commit in a named top-level field or the name of a response header carrying it, and MUST validate both paths as relative routes.
6b. WHEN the live part starts, it MUST send GET to the health path, or to `/` when none is set, before any other request; it MUST treat the target as ready when a named health path answers 2xx, or when `/` answers with any status other than 502, 503 or 504; otherwise it MUST retry and, after the last try, record the target not ready. [assumption: 3 tries, 2 s apart, counted in the live time limit]
6c. WHEN the target is ready and has a revision check, the live part MUST read the running commit with one GET before any probe and compare it with the assessed revision's `commit_sha`; the two match when both are hexadecimal, at least 7 characters long, and one is a prefix of the other, ignoring case.
6d. WHEN the running commit does not match the assessed commit, the live part MUST send no further request and MUST record outcome `unavailable` with reason `revision_mismatch`, the running commit and the assessed commit.
6e. WHEN the target has no revision check, or its check yields no hexadecimal commit of at least 7 characters, the live part MUST continue and MUST record revision verification `not_declared` or `not_reported`; on a match it MUST record `verified`.
6f. WHEN a user chooses a target with no revision check in the start dialog, the view MUST say that live evidence will not be checked against the assessed revision.

### Order and budget

7. WHEN an assessment has a target, the runner MUST complete static evidence collection before planning probes, run the planned live part before specialist reviews so they receive live findings as leads, run one follow-up round for probes specialists proposed (@.archcore/code-quality/budgeted-exploratory-review.spec.md clauses 23–27), and MUST score only after the follow-up round ends or stops (amended 2026-12-18, decision @.archcore/code-quality/category-reviews-become-specialists.adr.md).
7a. WHEN the follow-up round runs, it MUST send only proposals the probe planner accepted, under the same level, disposable, rate and request limits as planned probes, counting its requests in the live part's limits.
8. WHEN the live part runs, it MUST stop at its own time limit and request limit and record which probes did not run. [assumption: 5 minutes and 300 probe requests for levels 0–1, 15 minutes for level 2, 10 minutes for browser audits, excluding the benchmark workload's configured duration]
9. WHEN the live part sends probes, it MUST rate-limit them per target. [assumption: 5 requests per second]
10. WHEN the live part sends any request, it MUST carry `X-DevAssistant-Benchmark` with the live part's run id, so tagged spans can be attributed. [assumption: reuse of the benchmark header]

### Level 0: passive checks

11. WHEN the live part receives a response, it MUST check security headers (`Strict-Transport-Security` on HTTPS, `Content-Security-Policy`, `X-Content-Type-Options`, frame protection), `Set-Cookie` flags (`Secure` on HTTPS, `HttpOnly`, `SameSite`), version banners (`Server`, `X-Powered-By` with a version) and error disclosure in 4xx and 5xx bodies (stack traces, framework debug pages, SQL errors).
12. WHEN a passive check fails on several routes, the runner MUST report one finding per rule with the affected route count and up to ten example routes.

### Level 1: safe probes (default)

13. WHEN level 1 or 2 runs, the live part MUST send only GET, HEAD and OPTIONS to a target not marked disposable; requests sent by page scripts during browser audits follow clause 31f instead.
14. WHEN the route authorization check reported a route unprotected for GET or HEAD, the live part MUST request it without credentials, with placeholders filled from probe hints or a fixed sample value, and MUST set the static finding `confirmed` when it answers 2xx with a body that is not the login page, and `not_reproduced` when it answers 401, 403 or a redirect to login.
15. WHEN the route authorization check reported a route unprotected only for state-changing methods and the target is not disposable, the live part MUST NOT send that method and MUST set the finding `not_tested` with reason `write_method_on_non_disposable_target`.
16. WHEN a detected framework plugin provides `exposure_probes`, the live part MUST send each probe whose linked configuration risk was reported, and MUST set that risk `confirmed` or `not_reproduced` from the probe's signature; a probe whose risk was not reported MAY run and MUST then emit its own finding when its signature matches.
17. WHEN level 1 or 2 runs, the live part MUST request a fixed list of common leaked paths (for example `/.env`, `/.git/HEAD`, backup and archive names, directory listings) and report each whose response matches its signature as a Security error.
18. WHEN level 1 or 2 runs, the live part MUST send one GET per sampled route with a foreign `Origin` and report a Security finding when the response allows that origin with credentials, or reflects it.
19. WHEN a probe needs authentication, the live part MUST use the target's auth mode under the benchmark credential rules (clauses 37–42, 47 and 48 of the assessment spec).
19a. WHEN level 1 or 2 reaches its first authenticated step without usable authentication, the live part MUST pause and ask the starting user (decision @.archcore/code-quality/live-checks-pause-for-developer-authentication.adr.md).
19b. WHEN the target uses HTTP login, the live part MUST NOT send a login before the starting user submits one.
19c. WHEN the starting user submits a Bearer token or a login, the live part MUST try it against the target and return the outcome.
19d. IF the user declines or ten minutes pass, THEN the live part MUST continue without authentication and apply failure clause 4.

### Level 2: active testing (disposable targets only)

20. WHEN level 2 runs and the target has a reset path, the live part MUST call it before write probes.
21. WHEN level 2 runs, the live part MUST send the state-changing methods skipped under clause 15 without credentials and set those findings `confirmed` or `not_reproduced`.
22. WHEN level 2 runs and a plugin identifies login routes, the live part MUST send a bounded series of failed logins and report a Security finding (CWE-307) when none is refused or slowed. [assumption: 20 attempts]
23. WHEN level 2 runs, the live part MUST run a ZAP active scan from a generated automation plan limited to the target origin and the project's known routes, and normalize each alert with its CWE, route and risk.
24. WHEN level 2 runs and an OpenAPI schema exists in the revision or can be built from route and parameter hints, the live part MUST run Schemathesis against it and report server errors and schema violations.
25. WHEN ZAP, Schemathesis or Lighthouse runs, it MUST run in the scanner container whose only network exit is the egress proxy allowing the pinned target address.
26. WHEN a level 2 alert has the same CWE and route as a static taint finding, the live part MUST set that taint finding `confirmed`.

### Live Performance

27. WHEN the chosen target has a saved benchmark profile for the project, the live part MUST run it unchanged (routes, workload, auth) through the existing k6 runner.
28. WHEN benchmark results arrive, the scoring service MUST compare each route's p95 latency and error rate with the project's budgets, or the defaults when none are saved. [assumption: p95 500 ms, error rate 1%]
29. WHEN a static Performance finding lies in a route's handler or in a symbol the symbol graph reaches from it, and that route exceeds its budget, the live part MUST set the finding `confirmed`. [assumption: up to 3 call hops]
30. WHEN tagged spans for a route arrive, the live part MUST report the mean database query count per request and MUST set an N+1 finding on that route `confirmed` when the count grows with the result size or exceeds the threshold. [assumption: 20 queries]
31. WHEN the live part runs a benchmark, the report store MUST also save it as a benchmark record linked to the report, and benchmark history MUST mark it as made by an assessment.

### Browser audits (Lighthouse)

31a. WHEN level 1 or 2 runs and the revision has indexed front-end routes or the user listed pages for the target, the live part MUST run Lighthouse on a bounded set of pages; otherwise it MUST record browser audits as not applicable. [assumption: up to 10 pages]
31b. WHEN the live part chooses pages, it MUST take user-listed pages first, then front-end routes ordered by screen views from browser telemetry when available, filling route parameters from probe hints or a fixed sample value.
31c. WHEN Lighthouse audits a page, it MUST run it several times and keep the median of each metric. [assumption: 3 runs]
31d. WHEN Lighthouse runs, it MUST use the project's saved form factor and throttling settings, or Lighthouse's defaults when none are saved, and record them.
31e. WHEN a page needs a login and the target uses HTTP login, the live part MUST log in once through the benchmark login flow and set the session cookies in the browser before auditing; WHEN the target uses Bearer authentication, pages behind login MUST be marked `not_tested` with reason `browser_auth_unsupported`. [assumption]
31f. WHEN the target is not marked disposable, the browser MUST abort requests to the target origin whose method is not GET, HEAD or OPTIONS, and the report MUST count them per page; WHEN the target is disposable, the browser MUST NOT block them. [assumption]
31g. WHEN a page requests a host other than the target, the egress proxy MUST allow it only if the project lists that host for browser audits, and the report MUST count blocked hosts per page.
31h. WHEN Lighthouse returns Performance metrics, the scoring service MUST compare Largest Contentful Paint, Total Blocking Time and Cumulative Layout Shift with the project's budgets or the defaults, and emit a Performance finding per page over budget. [assumption: 2.5 s, 200 ms, 0.1]
31i. WHEN Lighthouse reports a failed Accessibility audit, the runner MUST emit an Accessibility finding with the audit id, page and affected element count; WHEN the UI map links that page's route to a component with a static accessibility finding of the same kind, the live part MUST set that static finding `confirmed`.
31j. WHEN Lighthouse reports failed HTTPS or CSP audits, the runner MUST emit Security findings; WHEN it reports console errors or deprecated browser features, the runner MUST emit Reliability findings. SEO audits MUST NOT be scored.
31k. WHEN Lighthouse runs, it MUST NOT have access to DIA's networks, credentials other than the target's session cookies, or the host file system.

### Evidence, confirmation and scoring

32. WHEN the live part emits a finding, the runner MUST normalize it with rule, category (Security, Reliability, Performance or, for browser audits, Accessibility), severity, method, route template or page, level, target-independent stable evidence id and, when the route maps to a handler, its source location.
33. WHEN a 5xx response occurs during probes or the benchmark, the runner MUST emit a Reliability finding per route with the status count.
34. WHEN a static finding could be tested by a probe at a level that did not run, the report MUST mark it `not_tested` with reason `level_not_selected`, `login_failed`, `budget`, `target_unreachable`, `target_unhealthy`, `revision_mismatch` or `no_route_mapping`.
35. WHEN the evaluator scores Security, Reliability, Performance or Accessibility, it MUST receive live findings, confirmation states and live coverage alongside static evidence, and MUST cite them like static evidence.
36. WHEN the rubric weighs a finding, it MUST weigh a `confirmed` finding more than the same finding unconfirmed, and MUST keep a `not_reproduced` finding at its static weight.
37. WHEN the live part reached no route or sent no probe, the evaluator MUST NOT treat its zero findings as evidence that defects are absent.
38. WHEN Architecture, Maintainability, Process, Testing, Documentation or Localization is scored, the evaluator MUST NOT use live evidence; Accessibility MAY use only browser-audit evidence.

### Report and comparison

39. WHEN an assessment with a target completes, the report store MUST persist the target's name and origin, level, auth mode (never credentials), health path, revision verification state with the running commit when one was read, benchmark workload and budgets, live tool versions, probe and request counts, audited pages with Lighthouse runs, form factor and throttling, blocked request and host counts, live time used, live outcome (`completed`, `partial`, `unavailable`, `not_run`) and reason.
40. WHEN tagged spans arrive, the report MUST state how many of the project's known routes the live part reached.
41. WHEN the report store persists a live finding, it MUST keep method, route template, status, timing, matched rule and header or cookie names and flags; a disclosure finding MAY keep an excerpt of at most 256 characters with secret patterns redacted. [assumption: 256]
42. WHEN a report is displayed, the view MUST show a Live checks section with the outcome, target, level, revision verification state and live findings, and MUST show each static finding's confirmation state.
43. WHEN compared reports differ in live outcome, target, level, revision verification state, auth mode, workload, budgets, live tool versions, audited pages, Lighthouse form factor or throttling, or only one has live evidence, the dashboard MUST mark score deltas as non-equivalent.

## Constraints & Invariants

- The app never builds, starts or runs project server code, tests or commands; the live part only sends HTTP to a target the developer runs and loads its pages in the isolated headless browser.
- Writes, attempt-limit probes, ZAP active scans and fuzzing reach only targets marked disposable; on other targets the browser blocks writes that page scripts send to the target.
- A target is used only after a recorded ownership or authorization statement.
- The live part never hides the overall score; static evidence alone still scores every category it supports.
- Live evidence affects only Security, Reliability and Performance, and Accessibility through browser audits.
- Reports keep summaries, never request or response bodies, tokens, cookies or credentials.
- Core modules never name a framework; exposure probes and login routes come from plugin capabilities.
- Live evidence is environment-dependent; reports record the target and settings, and comparisons mark differences.
- Live evidence never comes from a target that reports a commit other than the assessed revision; a target that reports none is recorded as unverified. A matching commit does not prove that the running build has no uncommitted changes.

## Failure Behavior

1. IF the target fails origin validation, THEN the API MUST reject the start with the validation reason.
2. IF the target has no ownership statement, or level 2 is requested for a target not marked disposable, THEN the API MUST reject the start with the reason.
3. IF the target cannot be reached, or is not ready under clause 6b, THEN the live part MUST record `unavailable` with reason `target_unreachable` or `target_unhealthy` and the last status or error, and the assessment MUST score from static evidence.
3a. IF the running commit does not match the assessed revision (clause 6d), THEN the assessment MUST score from static evidence and findings the live part could have tested MUST be marked `not_tested` with reason `revision_mismatch`.
4. IF login or its CSRF bootstrap fails, THEN the live part MUST stop authenticated probes and the benchmark, continue unauthenticated probes, and mark affected findings `not_tested` with reason `login_failed`.
5. IF the live part reaches its time or request limit, THEN it MUST stop, record `partial` and list probes not sent.
6. IF the scanner container is not installed or fails, THEN the live part MUST record ZAP, Schemathesis and Lighthouse as unavailable and keep the results of probes that ran.
6a. IF a page fails to load or Lighthouse errors on it, THEN the live part MUST record that page as failed with the reason and continue with the next page.
7. IF the user cancels the assessment during the live part, THEN the runner MUST stop k6 and probes and save no successful report.
8. IF a response exceeds the size limit, THEN the passive checks MUST read only its headers and first bytes and record the truncation.

## Conformance

An implementation conforms when the live part is optional and runs after static evidence in the same assessment, sends only HTTP to a validated, pinned and authorized target that it found ready and, when the target reports a commit, running the assessed revision, keeps writes and active scanning to disposable targets, runs browser audits in the isolated scanner container with writes to non-disposable targets blocked, scores Security, Reliability, Performance and Accessibility with cited live evidence and confirmation states, never hides the overall score because of the live part, keeps summaries only, records live provenance and marks non-equivalent comparisons, and follows the failure behavior above.
