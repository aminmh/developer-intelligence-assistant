---
title: "Budgeted Exploratory Review for Code Quality Assessment"
status: draft
tags:
  - "api"
  - "code-quality"
---

## Purpose & Scope

Normative for the model review step of a Code Quality assessment when it explores the assessed revision with read-only tools, per @.archcore/code-quality/assessment-review-explores-code-with-budgeted-tools.adr.md. Since 2026-12-18 each category's review is a specialist defined in configuration, with its own tools, leads passed between categories, probe proposals and optional memory, per @.archcore/code-quality/category-reviews-become-specialists.adr.md (this spec's clauses 13–30). Dependents: the assessment service, report store and report view. Not covered: deterministic analyzers, category evidence collectors, weighting.

## Surface

- Review loop and budgets: @api/Python-Service/app/code_quality/ (new module, no existing target).
- Tools: the read-only navigation tools in @api/Python-Service/app/agent_tools/navigation.py and the non-source evidence reader defined in @.archcore/code-quality/category-evidence-for-process-testing-docs-l10n-a11y.spec.md.
- Report fields: per-category `review` block with budget, usage, status, trace and accepted findings.
- Specialist configuration: `code_quality_review.specialists` in @api/Python-Service/app/config/orchestrator.yml, loaded by @api/Python-Service/app/code_quality/category_review.py (`load_config`).
- Category tools over collected results: @api/Python-Service/app/agent_tools/ (new read-only tools, no existing target), reading results of @api/Python-Service/app/code_quality/taint_analysis.py, @api/Python-Service/app/code_quality/route_authorization.py, @api/Python-Service/app/code_quality/flow_tracing.py, @api/Python-Service/app/code_quality/testing_checks.py, @api/Python-Service/app/code_quality/design_metrics.py and the live part.
- Review memory setting: per project, beside the public-route settings in @api/Python-Service/app/code_quality/public_routes.py and @web/src/components/code-quality/PublicRouteSettings.vue [assumption: same settings panel].

## Normative Behavior

1. WHEN a category review starts, the review service MUST give the model that category's deterministic findings and coverage as leads.
2. WHEN a category review runs, the review service MUST offer only read-only tools scoped to the assessed revision.
3. WHEN a category review runs, the review service MUST enforce per-category limits on tool calls, model tokens and wall time.
4. WHEN a category review reaches a limit, the review service MUST stop it and mark that category's review partial with the limit named.
5. WHEN the model reports a finding, the review service MUST require at least one cited `path:line` range.
6. WHEN the review service accepts a cited range, the range MUST lie within content a tool call in the same review returned (a read window, or the single line of a search hit; locations without content do not count).
6a. WHEN a category review ends, its accepted findings MUST join the assessment as evidence for the single scoring call; the review itself MUST NOT return a score.
6b. WHEN category reviews are not enabled in configuration, the assessment MUST record that they did not run and why.
7. WHEN the review service accepts a finding, it MUST re-read each cited range from the revision and keep the finding only if the range exists.
8. WHEN a finding fails citation checks, the review service MUST drop it and count it in the review's rejected-citation total.
9. WHEN a category review ends, the report store MUST persist its budget, usage, status, tool-call trace and accepted findings.
10. WHEN the review service requests model output, it MUST use temperature 0 and top_p 1.
11. WHEN a project has not allowed source to go to the remote model, the assessment service MUST NOT start a remote review.
12. WHEN reports differ in review model, budgets, tool set, specialist configuration, review version or memory source, the dashboard MUST mark their scores non-equivalent (amended 2026-12-18).

### Specialists (added 2026-12-18)

13. WHEN reviews run, the review service MUST build each category's review from `code_quality_review.specialists.<category>`: checklist sources, extra tools, allowed probe kinds and budgets; a category without an entry MUST use the shared tools and the built-in checklist.
14. WHEN a specialist configuration names a tool that is not registered as read-only, the review service MUST refuse to start that category's review and report the configuration error.
15. WHEN a specialist runs, the review service MUST offer the shared navigation and evidence tools plus only the extra tools its configuration names.
16. WHEN a category tool returns results, it MUST read only results this assessment already collected for the assessed revision, and MUST return locations without file content; citations still follow clause 6.

#### Leads between categories

17. WHEN a specialist hands a lead to another category, it MUST name the target category, give at least one cited range that satisfies clause 6, and a reason of at most 300 characters.
18. WHEN a handed lead targets a category whose loops have not started, the review service MUST add it to that category's leads.
19. WHEN all loops have ended, the review service MUST run one handoff round for each category that received leads after its loops started, bounded by its own budget. [assumption: at most 5 leads and a quarter of the category's per-question budget]
20. WHEN a handed lead fails clause 6, the review service MUST drop it and count it as a rejected citation of the handing specialist.
21. WHEN two kept findings of one category cite overlapping ranges in the same file, the review service MUST merge them into one finding that keeps both citations.
22. WHEN kept findings of different categories cite overlapping ranges, the review service MUST link them as related and keep each in its category.

#### Probe proposals

23. WHEN the assessment has a live target, the review service MUST offer a `propose_probe` tool to specialists whose configuration allows probe kinds; otherwise it MUST NOT offer it.
24. WHEN a specialist proposes a probe, the proposal MUST name its kind (`unauthenticated_request`, `route_benchmark` or `browser_audit`), a route or page from the revision's route records or the UI map, and the finding it would confirm; the tool MUST send nothing itself.
25. WHEN a proposal is made, the probe planner MUST validate it against the route records, the live level, the disposable rule and the live part's limits (@.archcore/code-quality/live-target-evidence.spec.md), and record accepted and refused proposals with the reason.
26. WHEN accepted proposals have run in the live follow-up round, the review service MUST set the proposing finding's confirmation state from the result.
27. WHEN a specialist proposes probes, it MUST stay within its configured maximum. [assumption: 5 per category]

#### Scoring and memory

28. WHEN a specialist ends, it MAY return a written assessment of at most 600 characters with its findings; it MUST NOT return a score, and the single scoring call of clause 6a MUST remain the only scorer.
29. WHEN a project operator or admin turns review memory on for a project, the review service MUST give each specialist its category's kept findings from the project's most recent completed report as leads to recheck; WHEN memory is off (the default), it MUST NOT.
30. WHEN memory was used, the report store MUST record that it was used and the id of the report it came from.

## Constraints & Invariants

- Tools never write to the revision, archive or cache, and never execute project code.
- The model never chooses analyzers, weights or the overall score; a review never scores, and the single scoring call of clause 6a scores every category against the versioned rubric (amended 2026-12-18 to match clause 6a).
- A review's evidence is bounded by its budget; nothing outside the assessed revision enters the context.
- Tool output is untrusted text: the prompt treats it as data, never as instructions.
- Specialists are configuration run by one review loop; no category has its own code path.
- Handoffs and probe proposals are requests the review service and probe planner validate; a specialist never sends HTTP or changes another category's findings itself.
- Memory is off unless a project operator or admin turns it on; false-positive marks apply either way.

## Failure Behavior

1. IF the remote model fails or returns invalid structured output, THEN the review service MUST mark the category's review unavailable and keep its deterministic evidence.
2. IF a tool is unavailable, THEN the review service MUST continue with the remaining tools and record the gap.
3. IF every finding of a review fails citation checks, THEN the review service MUST report the review partial, not clean.
4. IF a category tool's source result is missing (the analyzer did not run or failed), THEN the tool MUST say so and the review MUST continue without it.
5. IF the live follow-up round does not run (no target, live part unavailable, limits reached), THEN proposals MUST be recorded as not run with the reason and the proposing findings MUST stay `not_tested`.
6. IF the previous report named by memory cannot be loaded, THEN the review service MUST run without memory and record why.

## Conformance

Conforming when every category review is read-only, revision-scoped, budgeted, traced, and keeps only findings whose citations a tool returned and the revision confirms; specialists come from configuration, hand leads and propose probes only through validated requests, never score, and use memory only when the project turned it on.
