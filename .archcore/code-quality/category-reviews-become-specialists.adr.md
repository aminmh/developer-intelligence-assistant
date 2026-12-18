---
title: "Category Reviews Become Specialists Defined in Configuration"
status: draft
tags:
  - "api"
  - "code-quality"
---

## Context

@.archcore/code-quality/assessment-review-explores-code-with-budgeted-tools.adr.md gave every category a budgeted, tool-using review (@api/Python-Service/app/code_quality/category_review.py, `category-review-2`). Each category runs one loop per checklist question (`per_question: true` in @api/Python-Service/app/config/orchestrator.yml), seeded with its deterministic findings. All categories share the same eight navigation and evidence tools and differ mainly in their checklist (`CHECKLISTS`). Reviews return verified findings only; one scoring call applies one rubric to all ten categories (spec clause 6a).

On skiplanner `09c17755` the reviews raised recall by panel location from 27% to 36% (16 of 45) at about $0.55 per assessment, against a 40% target and a panel that cost $98.6 (@.archcore/code-quality/close-assessment-gaps-with-panel-review.plan.md, Clarifications). The remaining misses fall into two kinds. Some need evidence a category's review cannot reach with the shared tools (taint paths, the route authorization summary, test-to-code mapping, design metrics, live results). Others are cross-category: the review named the right issue at another location or under another category, and nothing connected the two. Security is furthest from the panel (20 against 30).

On 2026-12-18 the user proposed one expert agent per category, each responsible for its category. With the live part (@.archcore/code-quality/assessment-includes-live-target-evidence.adr.md), a specialist could also have a running app to check its leads against.

## Decision

1. **A specialist is configuration, not code.** Each category's review becomes a specialist defined in `code_quality_review.specialists.<category>`: its checklist sources, extra tools, probe kinds it may propose, and budgets. The existing loop in @api/Python-Service/app/code_quality/category_review.py runs every specialist. Adding or tuning a specialist means editing configuration.
2. **Own tools per category.** Besides the shared navigation and evidence tools, a specialist gets read-only tools over results the assessment has already collected: Security gets taint paths, the route authorization summary and flow tracing; Performance gets static performance findings by route and live benchmark and span results; Testing gets the test-to-code map; Architecture and Maintainability get design metrics and LCOM4 method groups; Accessibility gets template findings and browser-audit results; Reliability gets error-handling findings and live 5xx results. These tools return locations, not content: a finding must still cite lines that a read or search tool showed (review spec clause 6).
3. **Leads pass between categories.** A specialist may hand a cited lead to another category with a short reason. Leads reach the target category's loops that have not started; after all loops end, each category that received leads runs one bounded handoff round. Findings in one category whose cited ranges overlap are merged; findings in different categories at overlapping ranges are linked, not removed, because one defect can count in two categories.
4. **Specialists propose live probes; the planner decides.** When the assessment has a live target, Security, Reliability, Performance and Accessibility specialists may propose probes (unauthenticated request to a known route, benchmark of a known route, browser audit of a known page). The probe planner validates each against the route records, the level and disposable rules and the live part's limits, and runs accepted proposals in one follow-up round. The result sets the proposing finding's confirmation state.
5. **One central scorer.** Specialists return findings and an optional short written assessment, never scores. One scoring call applies one rubric to all ten categories, as spec clause 6a already requires.
6. **Memory is the developer's choice.** A project setting, off by default, lets a project operator or admin turn on review memory. When on, each specialist receives its category's kept findings from the project's previous report as leads to recheck. The report records whether memory was used and which report it came from; reports that differ compare as non-equivalent. False-positive marks (@api/Python-Service/app/code_quality/false_positives.py) are explicit reviewer decisions and keep working whether memory is on or off.
7. **Security first.** Security is specialized and measured before the other categories, with the panel gold set and @api/Python-Service/scripts/panel_recall.py, then rerun on pizza-builder without retuning.

Decided by the user on 2026-12-18: points 2, 3, 4, 5 and 6 (memory optional and chosen by the developer). Point 1 answers the Enabling/Platform team's feedback that DIA is hard to maintain; point 7 reuses the existing measurement method. Both were recommended on 2026-12-18 and are open to change.

## Alternatives

- **Ten separately coded agents.** Rejected: ten modules to maintain, against the platform team's feedback that DIA is hard to maintain.
- **Each specialist scores its own category.** Rejected by the user: ten judges drift apart in what a score means; the single scorer stayed within one panel point on 9 of 10 categories.
- **A model and budget per category.** Not adopted on 2026-12-18; all specialists use the configured review model and the existing per-category budgets.
- **Memory always on.** Rejected by the user: memory changes results between runs, so the developer decides.

## Consequences

- Specialists stay off by default with reviews (`code_quality_review.enabled`), and need the remote model, tool-calling support and source consent as before.
- Category tools read only results the assessment collected; no new analyzer runs inside a review.
- Handoff rounds and probe proposals add tokens and requests; both are bounded and counted in the global token cap and the live part's request limit.
- The report trace gains handoffs, proposals and their outcomes, and the memory source.
- Assessment order becomes: static evidence, live part, specialist reviews, handoff round, live follow-up round, merging and confirmation, scoring (@.archcore/code-quality/live-target-evidence.spec.md clause 7 amended).
- The review version changes, so earlier reports compare as non-equivalent (review spec clause 12).
- Plugin-provided checklists per framework would deepen specialists further; they are an option in configuration, not part of this decision. [assumption]
