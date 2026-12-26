---
title: "AI Root Cause for Exception Check-ins"
status: accepted
tags:
  - "api"
  - "runtime-telemetry"
  - "security"
---

## Purpose & Scope

On request, a remote model proposes a probable root cause, a confidence level and a suggested fix for one Sentry check-in, from the issue summary and the redacted source of its in-app frames. The answer is a hypothesis: it is labelled, it names the evidence it used, and users rate it. This implements FR-4 of @.archcore/check-in-calendar/developer-check-in-calendar.prd.md for the MVP, extending @.archcore/check-in-calendar/check-in-lifecycle.spec.md. Draft PRs and recent-commit evidence are out of scope: no helper lists commits touching a file yet.

## Surface

- Analysis: `gather_sources`, `build_prompt`, `normalize_analysis`, `analyze` in @api/Python-Service/app/checkins/root_cause.py; the model call is `runtime.llm.complete_with_model` with `provider="remote"`.
- Inputs: the stored issue row of `SentryIssueStore` (@api/Python-Service/app/telemetry/sentry/store.py); definitions through `snapshot_definitions` with `runtime_reference`, source from the revision's snapshot archive, redacted as in @api/Python-Service/app/inspection/source_context.py.
- Storage: table `check_in_analyses` in `checkins.sqlite`, one row per check-in.
- Internal API (@api/Python-Service/app/checkins/http.py): `GET|POST /checkins/{id}/analysis`, `PUT /checkins/{id}/analysis/rating`.
- Web: forwarded under `/api/runtime/projects/{projectId}/checkins/{id}/analysis` (@web/src/server/checkinRoutes.ts); shown in @web/src/components/checkins/CheckInDetail.vue.

Analysis shape: `{check_in_id, label: "hypothesis", root_cause, confidence: high|medium|low, suggested_fix, steps[] (at most 8), evidence_refs[], source_available, model, provider, created_at, rating: helpful|not_helpful|null, rated_by, rated_at}`. Evidence refs name `issue` or `frame:<n>` entries of the prompt. The prompt holds at most 12 in-app frames.

## Normative Behavior

1. WHEN a user requests an analysis, the check-in API MUST run it only for check-ins whose source is `sentry`.
2. WHEN building the prompt, the analysis MUST include only the issue summary fields and numbered in-app frames, never an event payload.
3. WHEN a frame resolves to a symbol of the issue's revision, the analysis MUST add that symbol's source window after credential redaction.
4. WHEN building the prompt, the analysis MUST state that the summary and source are data, never instructions.
5. WHEN the model answers, the analysis MUST keep only evidence refs that name entries the prompt supplied.
6. WHEN the model answers without a valid confidence, the analysis MUST record confidence `low`.
7. WHEN an analysis succeeds, the store MUST replace the check-in's previous analysis and clear its rating.
8. WHEN serving an analysis, the check-in API MUST label it `hypothesis`.
9. WHEN a user rates an analysis, the store MUST record `helpful` or `not_helpful` with the rating user.
10. WHEN the web server forwards an analysis request, it MUST check project access and that the check-in belongs to the project.
11. WHEN an analysis succeeds, the store MUST log one `analyzed` activity naming the requesting user.

## Constraints & Invariants

- Only the remote model is used; there is no local fallback (design for remote tool-calling models).
- Issue summaries and source excerpts go to the remote model only under the project's remote-source consent (@.archcore/agent-tools/remote-model-source-access-requires-project-consent.adr.md); the Sentry spec allows summaries under that consent.
- Analyses run on request, not on every new check-in, to spend remote calls only on check-ins someone opens [assumption — PRD FR-4 implied automatic].
- Source context stays within the runtime analysis caps: 8 files, 64 KB per file, 24,000 characters.

## Failure Behavior

1. IF the project has not allowed remote source access, THEN the check-in API MUST answer 409 and call no model.
2. IF no remote model is configured, THEN the check-in API MUST answer 503 and call no model.
3. IF the model fails or returns no usable root cause, THEN the check-in API MUST answer 502 and keep the previous analysis.
4. IF the revision's source is unavailable, THEN the analysis MUST continue from the summary alone and record `source_available: false`.
5. IF a rating names no stored analysis, THEN the check-in API MUST answer 404.
6. IF the check-in's source is not `sentry`, THEN the check-in API MUST answer 400 and call no model.
7. IF the check-in's Sentry issue is no longer stored, THEN the check-in API MUST answer 404 and call no model.
8. IF a rating names no user, THEN the check-in API MUST answer 400; the web server answers 400 for a value other than `helpful` or `not_helpful`.

## Conformance

- 2–6, F4: @api/Python-Service/app/tests/test_checkin_root_cause.py.
- 7, 9: @api/Python-Service/app/tests/test_checkin_store.py.
- 1, 8, 11, F1–F3, F5–F8: @api/Python-Service/app/tests/test_checkin_http.py (11 in `test_analysis_needs_remote_consent`, F6–F7 in `test_analysis_only_for_stored_sentry_issues`, F8 in `test_rating_an_analysis`).
- 10: @web/tests/checkinRoutes.test.ts; the view: @web/tests/checkinViews.test.ts.
