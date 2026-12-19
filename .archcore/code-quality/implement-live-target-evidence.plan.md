---
title: "Implement Live Target Evidence in the Assessment"
status: draft
tags:
  - "api"
  - "code-quality"
  - "frontend"
  - "security"
---

## Declared Delta

- Creates: the assessment's optional live part (passive checks, safe probes, active testing on disposable targets, live Performance, browser audits), the `exposure_probes` plugin capability, and an optional scanner container behind an egress proxy.
- Modifies: assessment start and ordering, saved targets (ownership statement, disposable mark, reset path, extra hosts, budgets), report provenance and comparison, the rubric, benchmark history, and the Code Quality view.
- Retires: the rule that live latency never reaches the Performance score (assessment spec clauses 44 and 60, amended).
- Decision: @.archcore/code-quality/assessment-includes-live-target-evidence.adr.md; contract: @.archcore/code-quality/live-target-evidence.spec.md.

## Goal

Let an assessment test the running app the developer started, in the same run as the static assessment, and count what it confirms in the Security, Reliability, Performance and Accessibility scores, without the app ever building or starting project code.

## Architecture

The live part is a stage of `assess_revision` in @api/Python-Service/app/code_quality/service.py, after static evidence and before specialist reviews and scoring. Levels 0 and 1 run in the API process with the same HTTP client rules as regression replay (@api/Python-Service/app/regression/replay.py) and the origin validation and DNS pinning of @api/Python-Service/app/code_quality/performance.py. Live Performance reuses the k6 runner and run registry of @.archcore/code-quality/benchmarks-run-in-background-one-at-a-time.adr.md. ZAP, Schemathesis and Lighthouse run in an optional scanner container on an internal network whose only exit is an egress proxy, as for MCP servers (@.archcore/agent-tools/mcp-servers-reach-only-allowlisted-hosts-through-egress-proxy.adr.md). Framework knowledge (exposure probes, login routes) comes from plugins; core code never names a framework.

## Tasks

### Phase 0 — Contract

1. Accept the ADR and spec; record the user's choice on page-script writes (block on non-disposable targets, or Lighthouse on disposable targets only) and confirm the `[assumption]` limits and budgets. — @.archcore/code-quality/assessment-includes-live-target-evidence.adr.md, @.archcore/code-quality/live-target-evidence.spec.md
2. Check and record licences for k6, ZAP, Schemathesis, Lighthouse and Chrome, as the bundled-rules ADR did. — @api/THIRD_PARTY_NOTICES.md, @.archcore/code-quality/bundled-security-rules-are-redistributable.adr.md

### Phase 1 — Targets and orchestration

3. [x] Extend saved targets with an ownership statement (user, time), the disposable mark and reset path, extra hosts for browser audits, and Performance budgets; keep replay's per-check disposable setting readable until migrated. — @api/Python-Service/app/code_quality/performance.py (`PerformanceStore`), @api/Python-Service/app/regression/replay_service.py
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py -k "targets or reset_path or ownership_statement"` @ 7968007
4. [x] Accept an optional target and level when starting an assessment; validate role, origin, ownership statement and level 2's disposable rule; return 409 with the active run id when the user has a benchmark, replay or live part running. — @api/Python-Service/app/code_quality/http.py, @web/src/server/codeQualityRoutes.ts
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py -k "live_start or level_two or levels_unknown or origin_validation or refuses_live or exclude_each_other or active_run_id or replay_of_the_user"` @ 7968007
5. [x] Add the live stage to the assessment with its own time and request limits, cancellation that stops k6 and probes, and the run-id header on every request. — @api/Python-Service/app/code_quality/service.py (`assess_revision`), new live module under @api/Python-Service/app/code_quality/ (no existing target)
   - note: stopping k6 on cancellation is proven with task 12, when the live part first runs k6.
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py -k "run_header or writes_never or limits_make or cancellation or unreachable or unexpected or after_static or cancelled"` @ 7968007
6. [x] Persist live provenance and mark comparisons non-equivalent per assessment spec clause 18 and live spec clause 43. — @api/Python-Service/app/code_quality/service.py (`ReportStore`)
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py -k "provenance or without_a_target or after_static"` and `npx tsx --test tests/codeQualityReportEquivalence.test.ts` (in web/) @ 7968007

### Phase 2 — Levels 0 and 1

7. [x] Passive checks on every live response: security headers, cookie flags, version banners, error disclosure; one finding per rule with route counts and examples. — new live module
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py -k "passive or disclosure or well_configured"` @ aaf5cfb
8. [x] Confirm or refute unprotected routes from the route authorization check with unauthenticated GET or HEAD; mark state-changing ones `not_tested` on non-disposable targets. — new live module, @api/Python-Service/app/code_quality/route_authorization.py
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py -k "unprotected or level_zero or budget"` @ aaf5cfb
9. [x] Add the `exposure_probes` capability and its records; provide probes in the Laravel and Symfony plugins for the configuration risks they already report (for example Telescope, Debugbar, the Symfony profiler), chosen from each framework's own guidance. — @api/Python-Service/app/agent/core/capability.py, @api/Python-Service/app/agent/plugins/frameworks/laravel/, @api/Python-Service/app/agent/plugins/frameworks/symfony/
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py tests/test_framework_fixtures.py -k "exposure or fixture_records_match_expected"` @ aaf5cfb
10. [x] Probe the fixed list of leaked paths and run the CORS probe. — new live module
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py -k "leaked or cors"` @ aaf5cfb
11. [x] Normalize live findings and confirmation states; change the rubric so confirmed findings weigh more and `not_reproduced` keeps static weight; bump the rubric version. — @api/Python-Service/app/code_quality/rubrics/, @api/Python-Service/app/code_quality/service.py
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py -k "weighs_more or reach_the_report"` @ aaf5cfb

### Phase 3 — Live Performance

12. [x] Run the target's saved benchmark profile inside the assessment; save it as a benchmark record linked to the report and marked in history. — @api/Python-Service/app/code_quality/performance.py
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py -k "benchmark_profile or own_k6_port or saves_a_record or no_benchmark or stops_k6"` @ efc7355
13. [x] Score routes against budgets; confirm static Performance findings reachable from slow routes through the symbol graph. — new live module, @api/Python-Service/app/inspection/queries.py
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py -k "three_hops or slow_route"` @ efc7355
14. [x] Report per-request database query counts from tagged spans and confirm N+1 findings. — @api/Python-Service/app/telemetry/runtime.py (`span_time_breakdown`)
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py -k "tagged_spans or runtime_unavailable"` @ efc7355

### Phase 4 — Scanner container and level 2

15. Add the scanner container and its egress proxy as an optional Compose profile, outside the default install; pin images by digest. — @api/docker-compose.yml, new scanner image (no existing target)
   - note: implemented at d635614 (@api/scanner/); the proxy and service logic pass `pytest tests/test_code_quality_live.py -k "egress_proxy or scanner_service or without_the_scanner"`. Open: the digests (`LIVE_SCANNER_ZAP_DIGEST`, `LIVE_EGRESS_PYTHON_DIGEST`) need registry access to look up, and the image has not been built, so this task is not proven yet.
16. Run a ZAP active scan from a generated automation plan limited to the target and known routes; normalize alerts by CWE and route; confirm matching taint findings. — new live module, @api/Python-Service/app/code_quality/taint_analysis.py
   - note: plan generation, normalization and taint confirmation pass `pytest tests/test_code_quality_live.py -k "zap or pinned_target_only"` at d635614; the ZAP command line in @api/scanner/service.py is unproven until a built image runs it against pizza-builder (task 26).
17. Run Schemathesis against the revision's OpenAPI document or one built from route and parameter hints. — new live module, @api/Python-Service/app/agent/plugins/frameworks/laravel/probe_hints.py
   - note: schema choice, JUnit parsing and normalization pass `pytest tests/test_code_quality_live.py -k "schemathesis or openapi or scanner_service"` at d635614; the Schemathesis command line is unproven until a built image runs it (task 26).
18. [x] Write confirmation of state-changing unprotected routes and attempt-limit probes on login routes, after the reset path. — new live module
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py -k "level_two_resets or level_one_gets_no_writes or attempt_limits"` @ d635614

### Phase 5 — Browser audits

19. Run Lighthouse in the scanner container: page choice from user-listed pages, the UI map and browser-telemetry screen views; median of repeated runs; recorded form factor and throttling. — @api/Python-Service/app/projects/frontend/ui_map.py, @api/Python-Service/app/telemetry/browser.py, new live module
   - note: page choice, medians and recorded settings pass `pytest tests/test_code_quality_live.py -k "pages_come_from or not_applicable or median_run or settings"` at 8ebe670; running Lighthouse (@api/scanner/audit.mjs) is unproven until a built scanner image audits pizza-builder (task 26).
20. Log in through the benchmark HTTP login and set session cookies in the browser; mark Bearer-only pages `not_tested`.
   - note: the login, the cookie hand-off and `not_tested` pages pass `pytest tests/test_code_quality_live.py -k "logged_in_once or failed_login_or_bearer or own_login_path"` at 8ebe670; setting the cookies in Chromium is unproven until the image runs (task 26).
21. Block non-GET requests to non-disposable targets and hosts outside the project's list; count both per page.
   - note: the egress allowlist and counting pass `pytest tests/test_code_quality_live.py -k "writes_blocked or egress_proxy"` at 8ebe670; the browser's request abort in @api/scanner/audit.mjs is unproven until the image runs (task 26).
22. [x] Map Lighthouse results to categories; confirm static accessibility findings through the UI map's route-to-component links. — @api/Python-Service/app/code_quality/frontend_checks.py, @api/Python-Service/app/code_quality/accessibility_checks.py
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py -k "map_to_categories or browser_audits_are_unavailable"` @ 8ebe670

### Phase 6 — View

23. Target settings (ownership statement, disposable mark, reset path, extra hosts, budgets) and the start dialog's target and level choice. — @web/src/components/code-quality/PerformanceSetup.vue, @web/src/components/CodeQualityView.vue
   - note: implemented at 735de58 (@web/src/components/code-quality/performance/TargetForm.vue, @web/src/components/code-quality/LiveCheckChoice.vue); `npm run lint`, `npx tsx --test tests/codeQualityLiveReport.test.ts` and `vite build` pass. Not yet used in a browser: it is checked during task 26.
24. Live checks section in the report: outcome, target, level, live findings, confirmation badges on static findings, blocked-request counts, routes reached. — @web/src/components/CodeQualityView.vue
   - note: implemented at 735de58 (@web/src/components/code-quality/LiveChecksReport.vue, @web/src/code-quality/liveReport.ts); the same checks pass. Not yet seen with a real report: it is checked during task 26.

### Phase 7 — Verification

25. [x] Unit and API tests against a local stub server: each passive check, probe signatures, confirmation states, no non-GET to non-disposable targets, limits, cancellation, failure behavior. — @api/Python-Service/app/tests/
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py tests/test_no_source_regex.py` @ 108d77d
25a. [x] Readiness and running commit (spec clauses 6a–6f, failure clauses 3 and 3a): target health path and revision check, readiness retries with gateway errors as not ready, commit match before any probe, `revision_mismatch` / `target_unhealthy` / `target_unreachable` reasons, revision state in report, history, evaluator input and comparison. — @api/Python-Service/app/code_quality/live.py, @api/Python-Service/app/code_quality/performance.py
   - proof: `docker compose run --rm --no-deps python-api python -m pytest tests/test_code_quality_live.py -k "health_path or commits_match or gateway_error or named_health or still_starting or running_commit or no_usable_commit or not_declared or unreachable"` @ 12db574
25b. [x] Target form fields for the health path and revision check, a start-dialog warning when the target reports no commit, and the revision state in the Live checks view. — @web/src/components/code-quality/performance/TargetForm.vue, @web/src/components/code-quality/LiveCheckChoice.vue, @web/src/components/code-quality/LiveChecksReport.vue
   - proof: `cd web && npx --no-install tsx --test tests/codeQualityLiveReport.test.ts tests/codeQualityReportEquivalence.test.ts` @ 12db574
26. Run level 1 and live Performance against pizza-builder and skiplanner started locally by the developer; sample every confirmed finding for correctness; give each target a revision check so the run proves `verified`. — needs the developer to start both apps; user approval before running
27. Run level 2 and browser audits against a disposable copy of one of them. — user approval before running
28. Record results in Clarifications.

## Acceptance Criteria

- An assessment without a target behaves exactly as before, and its report compares as equivalent to earlier static-only reports with the same settings.
- With a target, one run produces one report whose Security, Reliability, Performance and Accessibility scores cite live evidence, and whose other categories use none.
- A request log of every live run shows no method other than GET, HEAD and OPTIONS sent to a non-disposable target, page scripts included.
- On pizza-builder and skiplanner, every `confirmed` finding in a sample is a real issue, and the unprotected routes the static check reports are each confirmed, refuted or marked `not_tested` with a reason.
- A failed or unreachable target never hides the overall score; the report states the live outcome and reason.
- Reports store no request or response bodies, tokens, cookies or credentials.
- Levels 0 and 1 finish within their limits on both projects; the live part's time is reported apart from the static part's.

## Dependencies

- @.archcore/code-quality/codebase-quality-assessment.spec.md — amended clauses 18, 26, 44, 60 and 96.
- @.archcore/regression/developer-runs-targets-app-only-sends-http.adr.md and @.archcore/regression/replay-writes-only-on-disposable-targets.adr.md — the rules the live part follows.
- @.archcore/code-quality/benchmarks-run-in-background-one-at-a-time.adr.md — run limits and k6 runner.
- @.archcore/code-quality/category-reviews-become-specialists.adr.md — specialists receive live findings and propose follow-up probes; the follow-up round is planned in @.archcore/code-quality/category-specialists.plan.md.
- Hazard: probes reach a production-like target → ownership statement, GET-only below level 2, rate limit → tested in task 25.
- Hazard: page scripts write to a non-disposable target → browser blocks and counts them → tested in task 25 and checked in task 26.
- Hazard: the scanner container is heavy on an 8 GB machine → optional profile, off by default.
- Hazard: live scores vary with the environment → provenance and non-equivalent comparisons.

## Clarifications

### 2026-12-19 — Readiness and running commit added (tasks 25a-25b) at 12db574

- The spec gained clauses 6a–6f (57b91a4) after review found that the live part only sent `GET /` and treated any status, a proxy's 502 included, as reachable, and never checked that the running app was the assessed revision.
- The live part now retries readiness 3 times, 2 s apart [assumption], reads the running commit from a JSON path or a header, and stops before any probe on a mismatch. A target with no revision check still runs and is recorded `not_declared`; the start dialog warns about it.
- A matching commit does not prove the running build has no uncommitted changes (spec constraint).
- Checks: the live test file plus `test_no_source_regex.py` give 89 passed; the full Python suite (integration tests deselected) fails the same 26 tests as `release.1.7.0`, compared test by test; web `tsc --noEmit`, the two live web test files (11 passed) and `vite build` pass. The form and view were not opened in a browser.

### 2026-12-19 — Task 25 proven at 108d77d; tasks 26-28 need the developer

- `tests/test_code_quality_live.py` holds 73 tests: passive checks, probe signatures, confirmation states, writes only to disposable targets, limits, cancellation, failure behaviour, the API start and lock rules, the benchmark, level 2, scanners, the egress proxy and browser audits. All use an in-process fake target except one, which runs a level 1 live part over real HTTP against a stub server on 127.0.0.1. The full Python suite (integration tests deselected) fails the same 26 tests as `release.1.7.0`.
- Tasks 26-27 need pizza-builder and skiplanner running locally, and a built scanner image (base image digests pinned, task 15) for level 2 and browser audits. They also check the Phase 6 view in a browser (tasks 23-24) and the scanner command lines (tasks 16, 17, 19-21).

### 2026-12-19 — Phase 6 implemented at 735de58; tasks 23-24 wait for a browser check in task 26

- Task 23: the target form has a "Live checks in assessments" group. The ownership statement and the disposable mark are shared `ToggleCard`s (rule shared-toggle-card); the form sends `ownership_statement` true or false only when the user changes it, and the API records it. Pages and extra hosts are one per line; empty lines are dropped on save; the reset path is sent only for disposable targets. Assessment setup has a "Live checks" choice: an operator picks a saved target of the project, level 0, 1 or 2 (2 is disabled for targets not marked disposable) and, for HTTP login targets, the login for this run. A choice without the ownership statement is not sent. A running assessment shows "Cancel assessment", which calls the cancel endpoint from Phase 1.
- Task 24: reports with `live` get a "Live checks" tab (`?section=live`) with outcome, target, level, requests, blocked counts, confirmation counts, tool status, live findings (each opens its row in the findings list), audited pages with medians, routes reached from the request log, and stages. Static findings carry a badge from `confirmation` (or `live.confirmations`): "Confirmed live" (bad tone), "Not reproduced live" (ok tone), or "Not tested live" with the reason; live findings carry "Live check".

### 2026-12-19 — Phase 5 implemented at 8ebe670; task 22 proven, tasks 19-21 wait for a built image

- Task 19: `code_quality/live_browser.py` runs at levels 1 and 2 after the benchmark. Pages: the target's `browser_pages`, then UI map routes (`ui_map_for_revision`; `:id`, `[id]` and `<id>` become placeholders filled from route parameters or `1`; redirects and wildcards skipped) ordered by screen views from `telemetry.browser.screen_views`, at most 10. No pages: `not_applicable`. Each page runs 3 times in a fresh Chromium; metrics are medians and audits come from the run with the median LCP. [assumption] No project setting for form factor and throttling exists yet, so Lighthouse's defaults (mobile, simulate) are used and recorded; a plan key `browser` is read when one is added. Browser audits add 10 minutes to the live time limit (clause 8).
- Task 20: HTTP login runs once in python-api with the saved login settings (CSRF field or header from the CSRF cookie, then the login POST, then the check path); `LiveSession.request(login=True)` allows that one POST to the target's own login path on any target. Only the cookies go to the scanner job, which drops them when the job ends; reports never hold them. Pages answering 401, 403 or a redirect to login are `not_tested` with `login_failed` or, for Bearer targets, `browser_auth_unsupported`, and are not audited.
- Task 21: @api/scanner/audit.mjs aborts requests to the target origin whose method is not GET, HEAD or OPTIONS when the target is not disposable, and counts them and hosts the proxy refused per page. The egress allowlist adds the target's `browser_hosts` on ports 443 and 80 (or the listed port).
- Task 22: pages over LCP 2.5 s, TBT 200 ms or CLS 0.1 (or saved budgets) are `lighthouse-page-over-budget` Performance findings; failed accessibility audits are `lighthouse-<audit>` Accessibility findings with the element count and confirm static accessibility findings of the same kind (fixed audit-to-rule table) in the route's component file; `is-on-https`, `csp-xss` and `redirects-http` are Security, `errors-in-console`, `deprecations` and `inspector-issues` Reliability; SEO is ignored. Untouched static accessibility findings are `not_tested` (`no_route_mapping`).
- Checks: the full Python suite (integration tests deselected) fails the same 26 tests as `release.1.7.0`; `node --check scanner/audit.mjs` passes.

### 2026-12-19 — Phase 4 implemented at d635614; task 18 proven, tasks 15-17 wait for a built image

- Task 15: `docker compose --profile scanner` adds `live-scanner` (@api/scanner/Dockerfile: ZAP base image, Schemathesis, Lighthouse, Chromium, and the job service @api/scanner/service.py) on the internal network `live_scanner`, and `live-egress` (@api/scanner/egress_proxy.py, standard library) on `live_scanner` and `live_egress`. python-api joins `live_scanner` and opens the proxy per job through a control endpoint guarded by `LIVE_EGRESS_CONTROL_TOKEN`, which the scanner does not get. The target is reached only at the address python-api pinned; extra hosts (browser audits) are resolved by the proxy and refused when private, loopback or link-local; refusals are counted per job. Images pin their base by digest through build arguments and do not build while a digest is empty. Without the profile, or without the token, level 2 scans are recorded `unavailable` and the run continues. [assumption] Tool versions ZAP 2.16.1, Schemathesis 4.0.3, Lighthouse 12.6.1 are listed in @api/THIRD_PARTY_NOTICES.md; they were not checked against a registry here.
- Task 16: the automation plan has a `replacer` job that adds the live run header to every request (clause 10), a `requestor` seeding `/` and the known GET routes (placeholders from the target's route parameters or `1`), an `activeScan` limited to the `live` context (origin plus one regex per known route) and at most 8 minutes, and a `traditional-json` report. Alerts with risk low or higher become one finding per plugin and route (`zap-<pluginid>`, severity from risk, CWE kept); a taint finding with the same CWE whose file or trace includes the route handler's file is `confirmed`; other taint findings stay `not_tested` (`scan_found_no_match`, `scanner_unavailable` or `scanner_failed`). Scans run unauthenticated.
- Task 17: the revision's own `openapi`/`swagger` JSON or YAML document is preferred, else one is built from the known routes with path parameters; Schemathesis failures become `schemathesis-server-error` (Reliability error) or `schemathesis-<check>` (Reliability warning).
- Task 18: the reset path is POSTed once before writes. Writes carry no credentials and an empty form body: 2xx, 3xx or 422 confirms, 401, 403 or a redirect to login refutes, 419 is `not_tested` with `csrf_required`. A disposable target at level 1 marks writes `level_not_selected`. Login routes are the target's HTTP login path and POST routes whose path ends in login, sign-in or session; 20 failed logins with a random user, stopping at 423, 429 or `Retry-After`; slowed means an attempt three times and 500 ms slower than the first ones. All 419 answers record `csrf_required` and no finding.
- Checks: the full Python suite (integration tests deselected) fails the same 26 tests as `release.1.7.0`; `docker compose config` and `docker compose --profile scanner config` validate.

### 2026-12-18 — Phase 3 implemented and proven at efc7355

- Task 12: [assumption] a target's saved benchmark profile is the routes (templates and filled paths) of its latest benchmark in the project, run with the target's current workload, budgets and auth (`performance.benchmark_profile`); without one the report says `no_benchmark_profile`. Level 0 runs no benchmark (`level_not_selected`). The benchmark runs in `code_quality/live_performance.py` through `execute_run`, with the live run id as k6's run header, so benchmark and probe spans share one tag. The assessment run takes a k6 control port from `LIVE_K6_API_PORTS` (6567, 6568) and the global `performance` limit; the live time limit grows by the workload's expected duration (clause 8). The record is saved under the live run id with `made_by: "assessment"`, which links it to `report.live.run_id`; benchmark history shows "run by an assessment". Cancelling during k6 stops k6 through its status API (failure clause 7, the part of task 5 left open) and saves neither report nor benchmark.
- Task 13: budgets are the target's p95 and error-rate thresholds, or 500 ms and 1%. A route over budget is a `live-route-over-budget` Performance finding; benchmark 5xx counts merge into `live-server-error`. [assumption] "Lies in a symbol the graph reaches" is file-level: a static Performance finding is in the route handler's file or in the file of a symbol reached within three calls (symbol-graph call edges, as flow tracing reads them). Over budget sets it `confirmed`, within budget `not_reproduced`.
- Task 14: tagged spans give, per route, traced requests and the mean and maximum database spans per request; [assumption] more than 20 on average is a `live-many-queries-per-request` finding and confirms static Performance findings that name N+1 or a query in a loop and are reachable from that route. Growth with result size is not measured (no result size is recorded). The report states known routes and routes reached (clause 40). Without ClickHouse the runtime part is recorded unavailable and the outcome is unchanged.
- Checks: the full Python suite (integration tests deselected) fails the same 26 tests as `release.1.7.0`; `npm run lint` (tsc) passes.

### 2026-12-18 — Phase 2 implemented and proven at aaf5cfb

- Tasks 7-10 live in `code_quality/live_checks.py`. Probes run first and the passive checks read every response the session received (kept in memory only), so probe responses are checked too. Live findings have `lv_` evidence ids from rule, method and route only; passive findings are one per rule (route `*`) with `route_count` and up to ten example routes. An error-disclosure excerpt is redacted first, then cut to 256 characters. A CSRF token cookie is not expected to be HttpOnly. A 5xx answer to a live request is a Reliability finding (clause 33).
- Task 8: a route is confirmed when an unauthenticated GET answers 2xx without a login form, refuted on 401/403, a redirect to a login path or a login form, otherwise `not_tested` with `inconclusive_response`. Placeholders take the target's `route_params` or `1`. At most 60 route probes. Reasons used: `level_not_selected`, `write_method_on_non_disposable_target`, `budget`, `no_route_mapping`, `target_unreachable`, `not_probed`.
- Task 9: `ExposureProbeRecord` (method GET or HEAD, path, status and body or Location signature, the `config_risks` rules it confirms, the guidance it follows) comes from an `exposure_probes` list in each plugin's `knowledge.yml`. Laravel: Telescope dashboard, Debugbar assets, Ignition health check. Symfony: profiler index redirect and profiler search. A matching probe confirms its linked risks and adds its own finding; a non-matching one refutes them. Framework fixture snapshots gained `exposure_probes.json`.
- Task 10: fourteen fixed leaked paths, each reported only when the body matches the file's signature (a 200 alone is not enough, so single-page apps that answer every path do not raise findings); the CORS probe sends a foreign `Origin` to `/` and up to four GET routes without placeholders, API routes first.
- Task 11: [assumption] a confirmed finding weighs 1.5 times its severity penalty in deterministic scoring; the evaluator is told the same rule and gets a `live_checks` summary (outcome, level, request and probe counts, confirmation states). Rubric versions move to `code-quality-rubric-10` and, with business rules, `-11`. Only Security, Reliability, Performance and Accessibility take live findings; false-positive marks apply to them.
- Checks: the full Python suite (integration tests deselected) fails the same 26 tests as `release.1.7.0`.

### 2026-12-18 — Phase 1 implemented and proven at 7968007

- Task 3: saved targets keep `disposable`, `reset_path` (dropped unless disposable), `browser_hosts` (at most 20 host names, optional port), `browser_pages` (at most 10 routes) and page budgets `lcp_ms`, `tbt_ms`, `cls` beside the existing `p95_ms` and `error_rate` thresholds. The ownership statement is recorded by `PerformanceStore.save_target` from `ownership_statement: true` (user id, time, origin), never taken from the payload, kept on later saves, withdrawn with `false`, and lapses when the origin changes. Replay's per-check disposable setting is unchanged.
- Task 4: `live: {target_id, level, login_credentials?}` on `POST .../assess?background=true`; live checks are refused without `background=true`. The web server requires operator access for a live start and fetches a Bearer token from the OS credential helper. The run claim adds the benchmark per-user key (limit 1) and a per-user replay key; replays now carry that key with a high limit, so a user's replay blocks their live start without changing how many replays a user may run. A live start blocked by either returns 409 with `active_run_id`.
- Task 5: `code_quality/live.py` runs after static evidence and before category reviews. [assumption] Level 2 own-request limit 600 (the spec gives none); passive reads keep at most 64 KB per response (failure clause 8). A failing stage leaves the outcome `partial` and keeps the others; a write to a non-disposable target is refused before sending. New `POST .../assessment-run/{run_id}/cancel`, owner only; a cancelled run is recorded `cancelled` and saves no report. Stopping k6 arrives with task 12.
- Task 6: `report.live` holds the provenance of clause 39 plus the request log (method, path, probe, status, time); history rows carry a short `live` summary. The view treats differing live settings, or live evidence in only one report, as non-equivalent (`liveDifferences` in @web/src/code-quality/reportEquivalence.ts).
- Found in passing: `code_quality/service.py` used `logger` without defining it; it is now defined.
- Checks: `app/tests/test_code_quality_live.py` (28 tests) and `web/tests/codeQualityReportEquivalence.test.ts` pass. The full Python suite fails the same 26 tests on this branch as on `release.1.7.0` without these changes.
